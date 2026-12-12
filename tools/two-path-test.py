r"""Two entry paths, cut one: do events created while path A is down reach the store through path B?

  python tools/two-path-test.py                       # 3 rounds cutting A, 1 cutting B, 1 cutting both
  python tools/two-path-test.py --rounds 3 --out evidence/local/39-two-path

Added 2026-12-09. Runs on one machine only, in a throw-away folder: a local store, two local collectors
(experiment.Lab, loopback TLS, throw-away tokens) and two path relays. No school VM, VPN, firewall, existing spool
or existing database is touched.

What a "path" is here. The school deployment has one entry path: PC -> school VPN -> one public IP of the VPC
virtual router -> collector 1 (8443) or collector 2 (8444). Both collectors sit behind that one VPN, one gateway and
one public IP, so cutting the VPN cuts both. This test models the design the school network does not offer: two
entry paths that fail separately. Each path is its own relay process (path A -> collector a, path B -> collector b)
with its own listening port. Cutting a path makes its relay drop open connections and accept new ones without
answering (a silent black hole, like the earlier VPN simulation). The other relay process is not touched.
Still shared in this model: the PC itself (sender process, spool disk), the loopback stack of one OS, and the store.

One round (same pacing as the school VPN rounds of 2026-11-22: 50 events before, 200 during, 0.2 s apart):
  1. 50 events with all paths open
  2. cut (A, B or both); 200 new events, each kept in the spool first, then sent at once with the real Sender
     (app/sender.py, path cooldown on). For each: created time, server ACK time, which path acknowledged
  3. before the cut ends: which of the new IDs are already in the store (read from the store's own database)
  4. reopen; the spool is drained; 20 more events must be accepted through the reopened path too
  5. sent IDs vs stored IDs: missing, duplicates
An event only counts as a server success when the collector answered 200/201 with its ID AND the ID is in the store
before the path was reopened. Events that only reached the spool are counted separately.

Evidence: <out>.json (every round, every event's times and path) and <out>.txt (the console). No tokens are written.
"""
import argparse
import contextlib
import datetime as dt
import json
import os
import socket
import sqlite3
import statistics
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(REPO / "app"), str(REPO / "tools")]
os.chdir(REPO)

from experiment import Lab, free_port  # noqa: E402
import sender as sender_module  # noqa: E402
from sender import Sender  # noqa: E402

TRIES = []  # per-attempt trace of the event being delivered: [path, outcome, ms]
_real_request = sender_module.request


def traced_request(url, *args, **kwargs):
    # Records each attempt the unchanged Sender.deliver makes: which path, HTTP status or exception class, time.
    start = time.perf_counter()
    try:
        status, data = _real_request(url, *args, **kwargs)
    except Exception as error:
        TRIES.append([url, type(error).__name__, round((time.perf_counter() - start) * 1000, 1)])
        raise
    TRIES.append([url, str(status), round((time.perf_counter() - start) * 1000, 1)])
    return status, data


sender_module.request = traced_request

TARGET_FIRST_SUCCESS_S = 2.0  # docs/SLO.md S1: first success within 2 s
TARGET_AVAILABILITY = 99.0  # docs/SLO.md S1: acknowledged in the first round / submitted, percent
LOG = []

RELAY = r'''
import os, socket, sys, threading, time
listen_port, target_port, control = int(sys.argv[1]), int(sys.argv[2]), sys.argv[3]
live, silent, lock = set(), [], threading.Lock()

def cut():
    try:
        return open(control).read().strip() == "cut"
    except OSError:
        return False

def pump(a, b, pair):
    # On EOF pass a half-close on and close both sockets only after BOTH directions ended. Closing a socket that
    # still has unread bytes makes Windows send a reset, which can throw away a response the client has not read yet
    # (the 2026-12-09 first PC run lost 1-4 ACKs per round this way on the path that was NOT cut).
    try:
        while True:
            data = a.recv(65536)
            if not data:
                break
            b.sendall(data)
        b.shutdown(socket.SHUT_WR)
    except OSError:
        pass
    finally:
        with lock:
            pair["open"] -= 1
            last = pair["open"] == 0
        if last:
            for s in (a, b):
                try:
                    s.close()
                except OSError:
                    pass

def watch():
    while True:
        if cut():
            with lock:
                for s in list(live):
                    try:
                        s.close()
                    except OSError:
                        pass
                live.clear()
        time.sleep(0.02)

server = socket.socket()
server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
server.bind(("127.0.0.1", listen_port))
server.listen(256)
threading.Thread(target=watch, daemon=True).start()
print("ready", flush=True)
while True:
    client, _ = server.accept()
    if cut():
        silent.append(client)  # accepted, never answered: the sender sees a timeout
        continue
    try:
        upstream = socket.create_connection(("127.0.0.1", target_port), timeout=2)
    except OSError:
        client.close()
        continue
    with lock:
        live.update((client, upstream))
    pair = {"open": 2}
    threading.Thread(target=pump, args=(client, upstream, pair), daemon=True).start()
    threading.Thread(target=pump, args=(upstream, client, pair), daemon=True).start()
'''


def say(line=""):
    LOG.append(str(line))
    print(line, flush=True)


def utc():
    # "+00:00", not "Z": the service parses with datetime.fromisoformat, which accepts "Z" only from Python 3.11
    # (found on the owner's PC with Python 3.10, 2026-12-09). Same format as service.now().
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="milliseconds")


class Path_:
    def __init__(self, name, target_url, work):
        self.name, self.port = name, free_port()
        self.control = Path(work) / f"path-{name}.state"
        self.control.write_text("open")
        self.proc = subprocess.Popen([sys.executable, "-I", "-c", RELAY, str(self.port), target_url.rsplit(":", 1)[1],
                                      str(self.control)], stdout=subprocess.PIPE, text=True)
        if self.proc.stdout.readline().strip() != "ready":
            raise RuntimeError(f"relay {name} did not start")
        self.url = f"https://127.0.0.1:{self.port}"

    def set(self, state):
        self.control.write_text(state)
        time.sleep(0.1)  # the relay polls every 20 ms

    def close(self):
        self.proc.terminate()
        self.proc.wait(10)


def stored(lab, ids):
    with contextlib.closing(sqlite3.connect(f"file:{lab.db}?mode=ro", uri=True)) as db:
        rows = [r[0] for r in db.execute("SELECT id FROM events")]
    wanted = set(ids)
    hits = [i for i in rows if i in wanted]
    return set(hits), len(hits) - len(set(hits))


def percentile(values, q):
    if not values:
        return None
    values = sorted(values)
    return values[min(len(values) - 1, max(0, round(q * (len(values) - 1))))]


def one_round(number, cut, before=50, during=200, after=20, interval=0.2, cooldown=5.0):
    run_id = f"{dt.datetime.now(dt.timezone.utc):%Y%m%dT%H%M%S%fZ}-two-path-cut-{''.join(cut)}-r{number}"
    work = Path(tempfile.mkdtemp(prefix="auditlab-two-path-"))
    lab = Lab(work)
    paths = {}
    try:
        lab.start("store")
        lab.start("a")
        lab.start("b")
        paths = {"A": Path_("A", lab.urls["a"], work), "B": Path_("B", lab.urls["b"], work)}
        by_url = {p.url: n for n, p in paths.items()}
        sender = Sender(str(work / "spool.db"), [paths["A"].url, paths["B"].url], lab.tokens["write"],
                        str(lab.cert), retain=False, cooldown=cooldown)
        origin, rows, marks = time.perf_counter(), [], {}
        session = "two-path-" + uuid.uuid4().hex[:12]

        def mark(step):
            marks[step] = dict(t_s=round(time.perf_counter() - origin, 4), utc=utc())

        def send(phase, index):
            event_id = uuid.uuid4().hex
            # Give each repaired path a real probe even in very short rounds. Select the
            # first two probe IDs before sending; route selection and actual ACKs stay unchanged.
            if phase == "after_reopen" and index < 2:
                while sender.first_choice(event_id) != index:
                    event_id = uuid.uuid4().hex
            event = dict(id=event_id, session=session, action="test", result="ok", at=utc())
            created = time.perf_counter() - origin
            kept = sender.enqueue(event)
            if phase == "during_cut" and len(cut) == len(paths) and index % 20:
                # Both paths cut: like the 2026-11-22 VPN rounds, only every 20th event tries (and times out on
                # both paths); the rest stay in the spool, so the pacing of 0.2 s holds.
                ok, attempts = False, 0
            else:
                TRIES.clear()
                ok, attempts = sender.deliver(event)
            done = time.perf_counter() - origin
            row = dict(phase=phase, index=index, id=event["id"], created_utc=event["at"], created_s=round(created, 4),
                       kept=kept["status"], first_choice="AB"[sender.first_choice(event["id"])], attempts=attempts,
                       acked=bool(ok), ack_s=round(done, 4) if ok else None,
                       ack_utc=utc() if ok else None, path=by_url[sender.last_endpoint] if ok else None)
            row["tries"] = [[by_url.get(u.rsplit("/events", 1)[0], u), outcome, ms] for u, outcome, ms in TRIES]
            TRIES.clear()
            rows.append(row)
            return row

        def paced(phase, count):
            start = time.perf_counter()
            for index in range(count):
                wait = start + index * interval - time.perf_counter()
                if wait > 0:
                    time.sleep(wait)
                send(phase, index)

        mark("started")
        paced("before_cut", before)
        for name in cut:
            paths[name].set("cut")
        mark("cut_started")
        paced("during_cut", during)
        during_ids = [r["id"] for r in rows if r["phase"] == "during_cut"]
        in_store_before_reopen, _ = stored(lab, during_ids)
        for r in rows:
            if r["phase"] == "during_cut":
                r["stored_before_reopen"] = r["id"] in in_store_before_reopen
        mark("checked_before_reopen")
        spool_only_at_reopen = sender.spooled()
        for name in cut:
            paths[name].set("open")
        mark("reopened")
        drained = sender.drain()
        mark("spool_drained")
        sender.down.clear()  # a fresh sender process after the repair would start with no cooldown
        paced("after_reopen", after)
        mark("ended")
        sent = [r["id"] for r in rows]
        found, duplicates = stored(lab, sent)
        for r in rows:
            r["stored_at_end"] = r["id"] in found
    finally:
        for p in paths.values():
            p.close()
        lab.close()

    cut_at = marks["cut_started"]["t_s"]
    cut_rows = [r for r in rows if r["phase"] == "during_cut"]
    server_ok = [r for r in cut_rows if r["acked"] and r["id"] in in_store_before_reopen]
    acked_not_stored = [r["id"] for r in cut_rows if r["acked"] and r["id"] not in in_store_before_reopen]
    spool_only = [r for r in cut_rows if not r["acked"]]
    latency = [r["ack_s"] - r["created_s"] for r in server_ok]
    rerouted = [r for r in server_ok if r["first_choice"] in cut]
    first_ok = min((r["ack_s"] for r in server_ok), default=None)
    first_rerouted = min((r["ack_s"] for r in rerouted), default=None)
    after_rows = [r for r in rows if r["phase"] == "after_reopen"]
    metrics = dict(
        run_id=run_id, name=f"two-path-cut-{''.join(cut)}-r{number}", environment="local two-path model",
        cut=list(cut), cooldown_s=cooldown, interval_s=interval, sent=len(rows), created_during_cut=len(cut_rows),
        cut_s=round(marks["reopened"]["t_s"] - cut_at, 2),
        server_acked_and_stored_during_cut=len(server_ok), acked_but_not_in_store=len(acked_not_stored),
        spool_only_during_cut=len(spool_only), spool_pending_at_reopen=spool_only_at_reopen,
        availability_percent=round(100 * len(server_ok) / len(cut_rows), 2),
        acked_by_path_during_cut={n: sum(r["path"] == n for r in server_ok) for n in "AB"},
        rerouted_events=len(rerouted),
        first_success_after_cut_s=round(first_ok - cut_at, 3) if first_ok is not None else None,
        first_rerouted_success_after_cut_s=round(first_rerouted - cut_at, 3) if first_rerouted is not None else None,
        rerouted_create_to_ack_ms=dict(first=round(1000 * (rerouted[0]["ack_s"] - rerouted[0]["created_s"]), 1) if rerouted else None,
                                       max=round(1000 * max(r["ack_s"] - r["created_s"] for r in rerouted), 1) if rerouted else None),
        timeouts_paid_on_cut_path=sum(r["attempts"] > 1 for r in cut_rows) if len(cut) < 2 else None,
        create_to_ack_ms=dict(p50=round(1000 * statistics.median(latency), 1) if latency else None,
                              p95=round(1000 * percentile(latency, .95), 1) if latency else None,
                              max=round(1000 * max(latency), 1) if latency else None),
        drain_delivered=sum(ok for ok, _ in drained), drain_failed=sum(not ok for ok, _ in drained),
        after_reopen_acked_by_path={n: sum(r["path"] == n for r in after_rows) for n in "AB"},
        missing_after_replay=len(set(sent) - found), duplicate_rows=duplicates)
    live_fail = {}
    for r in cut_rows:
        for name, outcome, _ms in r.get("tries", []):
            if name not in cut and outcome not in ("200", "201"):
                live_fail[outcome] = live_fail.get(outcome, 0) + 1
    metrics["live_path_failed_attempts_during_cut"] = live_fail  # by HTTP status or exception class
    misses = []
    if metrics["missing_after_replay"] or metrics["duplicate_rows"] or metrics["acked_but_not_in_store"]:
        misses.append("missing, duplicate or acknowledged-but-absent events")
    if len(cut) < 2:
        if metrics["availability_percent"] < TARGET_AVAILABILITY:
            misses.append("availability below 99% while one path was down")
        if metrics["first_success_after_cut_s"] is None or metrics["first_success_after_cut_s"] > TARGET_FIRST_SUCCESS_S:
            misses.append("first success later than 2 s")
        if metrics["acked_by_path_during_cut"][cut[0]]:
            misses.append("the cut path still acknowledged events (the cut did not work)")
        if not all(metrics["after_reopen_acked_by_path"].values()):
            misses.append("after reopening, both paths did not carry traffic")
    else:
        if metrics["server_acked_and_stored_during_cut"]:
            misses.append("events were acknowledged with both paths cut (the cut did not work)")
    metrics["slo_misses"] = misses
    metrics["marks"] = marks
    return metrics, rows


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--rounds", type=int, default=3, help="rounds cutting path A (default 3)")
    parser.add_argument("--no-controls", action="store_true", help="skip the cut-B and cut-both rounds")
    parser.add_argument("--cooldown", type=float, default=5.0)
    parser.add_argument("--out", default="evidence/local/39-two-path")
    parser.add_argument("--during", type=int, default=200, help="events created while cut (default 200, as on 11-22)")
    parser.add_argument("--before", type=int, default=50)
    parser.add_argument("--after", type=int, default=20)
    args = parser.parse_args()
    plan = [("A",)] * args.rounds + ([] if args.no_controls else [("B",), ("A", "B")])
    say(f"two-path test {utc()} | host {socket.gethostname()[:3]}… | python {sys.version.split()[0]} | {os.name}")
    results, all_rows = [], {}
    for number, cut in enumerate(plan, 1):
        m, rows = one_round(number, cut, before=args.before, during=args.during, after=args.after,
                            cooldown=args.cooldown)
        results.append(m)
        all_rows[m["run_id"]] = rows
        ack = m["acked_by_path_during_cut"]
        say(f"round {number} cut {'+'.join(cut)}: {m['cut_s']} s, new {m['created_during_cut']}, "
            f"server ACK+stored {m['server_acked_and_stored_during_cut']} (A {ack['A']}, B {ack['B']}), "
            f"spool only {m['spool_only_during_cut']}, availability {m['availability_percent']}%, "
            f"first success {m['first_success_after_cut_s']} s, rerouted {m['rerouted_events']} (create->ACK first "
            f"{m['rerouted_create_to_ack_ms']['first']} ms, max {m['rerouted_create_to_ack_ms']['max']} ms), "
            f"create->ACK p95 {m['create_to_ack_ms']['p95']} ms max {m['create_to_ack_ms']['max']} ms, "
            f"after reopen A {m['after_reopen_acked_by_path']['A']} B {m['after_reopen_acked_by_path']['B']}, "
            f"missing {m['missing_after_replay']}, duplicates {m['duplicate_rows']}, "
            f"live-path failed attempts {m['live_path_failed_attempts_during_cut'] or 0} | "
            f"{'PASS' if not m['slo_misses'] else 'FAIL: ' + '; '.join(m['slo_misses'])}")
    verdict = "PASS" if not any(m["slo_misses"] for m in results) else "FAIL"
    say(f"RESULT {verdict}")
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    report = dict(tool="tools/two-path-test.py", date_utc=utc(), verdict=verdict, platform=os.name,
                  python=sys.version.split()[0], model=__doc__.split("What a \"path\" is here.")[1].split("One round")[0]
                  .strip().replace("\n", " "), rounds=results, events=all_rows)
    out.with_suffix(".json").write_text(json.dumps(report, ensure_ascii=False, indent=1), "utf-8")
    out.with_suffix(".txt").write_text("\n".join(LOG) + "\n", "utf-8")
    raise SystemExit(0 if verdict == "PASS" else 1)


if __name__ == "__main__":
    main()
