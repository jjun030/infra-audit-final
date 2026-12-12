"""S1/S2 experiments against remote collectors, or a loopback rehearsal.

  python tools/school-experiment.py s1 --config CLIENT.json
  python tools/school-experiment.py s2 --config CLIENT.json --repeats 3
  python tools/school-experiment.py compare --config CLIENT.json --round 1
  python tools/school-experiment.py backup --config CLIENT.json --round 1
  python tools/school-experiment.py s2 --rehearsal --out DIR --scale 0.2

CLIENT.json lives outside the repository (addresses, tokens, SSH key path). Evidence uses
node labels instead of addresses. Faults stop the systemd service, never the VM.
Every round is kept, including rounds that miss the SLO.
"""
import argparse
import base64
import collections
import concurrent.futures
import csv
import datetime as dt
import json
import math
import shlex
import sqlite3
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from contextlib import closing
from http.client import HTTPException
from pathlib import Path

try:
    import psutil  # optional: only the client CPU column needs it (python -I skips user site-packages)
except ImportError:
    psutil = None

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))
from sender import Sender  # noqa: E402
from service import dbopen, now, pack, request  # noqa: E402

READ_IDS = """import json, sqlite3, sys
db = sqlite3.connect("file:/var/lib/infra-audit/events.db?mode=ro", uri=True)
rows = [json.loads(r[0]) for r in db.execute("SELECT body FROM events")]
print(json.dumps([e["id"] for e in rows if e["session"] == sys.argv[1]]))"""

BACKUP = """import sqlite3
src = sqlite3.connect("file:/var/lib/infra-audit/events.db?mode=ro", uri=True)
dst = sqlite3.connect("/root/auditlab-backup.db")
src.backup(dst)
dst.close()"""

SET_TTL = """import json, sys
path = "/etc/infra-audit/config.json"
cfg = json.load(open(path))
cfg["cache_ttl"] = float(sys.argv[1])
open(path, "w").write(json.dumps(cfg))"""


class Remote:
    environment = "school"

    def __init__(self, path):
        cfg = json.loads(Path(path).read_text())
        self.cfg, self.collectors = cfg, cfg["collectors"]  # {"collector-1": "https://..."}
        self.write_token, self.read_token, self.ca = cfg["write_token"], cfg["read_token"], cfg["ca"]
        self.spools = Path(path).resolve().parent / "spool"
        self.spools.mkdir(exist_ok=True)

    def ssh(self, node, *args):
        ssh = self.cfg["ssh"]
        allowed = self.cfg.get("layout", {}).get("roles", ("store", "collector-1", "collector-2"))
        if node not in ssh["hosts"] or node not in allowed:
            raise ValueError("not an assignment node")
        command = ["ssh", "-i", ssh["key"], "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes",
                   "-o", "StrictHostKeyChecking=yes", "-o", f"UserKnownHostsFile={ssh['known_hosts']}",
                   "-p", str(ssh.get("ports", {}).get(node, 22)), f"{ssh['user']}@{ssh['hosts'][node]}", shlex.join(args)]
        command[1:1] = ["-n", "-o", "ConnectTimeout=10"]
        tries = 1 if "mv $d/" in command[-1] else 3  # moving the data aside is the only step unsafe to repeat
        for attempt in range(1, tries + 1):
            try:
                return subprocess.run(command, check=True, capture_output=True, text=True, timeout=30,
                                      stdin=subprocess.DEVNULL).stdout
            except subprocess.TimeoutExpired:
                if attempt == tries:
                    raise RuntimeError(f"ssh to {node} timed out") from None

    def stop(self, node):
        self.ssh(node, "sudo", "systemctl", "stop", "infra-audit")

    def start(self, node):
        self.ssh(node, "sudo", "systemctl", "start", "infra-audit")

    def set_cache(self, ttl):
        for node in self.collectors:
            self.ssh(node, "sudo", "python3", "-c", SET_TTL, str(ttl))
            self.ssh(node, "sudo", "systemctl", "restart", "infra-audit")

    def stored(self, session):
        return json.loads(self.ssh("store", "sudo", "python3", "-c", READ_IDS, session))

    def backup(self, copy_to):
        self.ssh("store", "sudo", "python3", "-c", BACKUP)
        encoded = self.ssh("store", "sudo", "base64", "-w0", "/root/auditlab-backup.db")
        Path(copy_to).write_bytes(base64.b64decode(encoded))  # the copy on the PC is what gets restored

    def lose_store(self):
        self.stop("store")
        # The data files are moved aside, so a restore cannot accidentally reuse them.
        self.ssh("store", "sudo", "sh", "-c",
                 "d=/var/lib/private/infra-audit; a=/root/lost-$(date +%s%N); mkdir $a; mv $d/events.db* $a/")

    def restore(self, copy_from):
        ssh = self.cfg["ssh"]
        script = ("d=/var/lib/private/infra-audit; base64 -d > $d/events.db && "
                  "chown --reference=$d $d/events.db && chmod 600 $d/events.db")
        command = ["ssh", "-i", ssh["key"], "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes",
                   "-o", "StrictHostKeyChecking=yes", "-o", f"UserKnownHostsFile={ssh['known_hosts']}",
                   f"{ssh['user']}@{ssh['hosts']['store']}", shlex.join(["sudo", "sh", "-c", script])]
        subprocess.run(command, input=base64.b64encode(Path(copy_from).read_bytes()), check=True,
                       capture_output=True, timeout=120)
        self.start("store")

    def cpu(self):
        out = {}
        for node in ["store", *self.collectors]:
            values = [int(v) for v in self.ssh(node, "head", "-n", "1", "/proc/stat").split()[1:9]]
            out[node] = (sum(values), values[3] + values[4])  # total, idle + iowait
        return out

    def close(self):
        pass


class Rehearsal:
    """The same interface on loopback processes, so the harness can be tested without a VM."""

    environment = "windows-rehearsal"

    def __init__(self):
        from experiment import Lab

        self.temp = tempfile.TemporaryDirectory(prefix="auditlab-rehearsal-")
        self.lab, self.ttl = Lab(Path(self.temp.name)), 0
        self.lab.start("store")
        self.lab.start("a")
        self.collectors = {"collector-1": self.lab.urls["a"]}
        self.write_token, self.read_token = self.lab.tokens["write"], self.lab.tokens["read"]
        self.ca, self.spools = str(self.lab.cert), Path(self.temp.name)

    def stop(self, _):
        self.lab.stop("a")

    def start(self, _):
        self.lab.start("a", self.ttl)

    def set_cache(self, ttl):
        self.ttl = ttl
        self.stop(None)
        self.start(None)

    def stored(self, session):
        with closing(sqlite3.connect(self.lab.db)) as db:
            rows = [json.loads(r[0]) for r in db.execute("SELECT body FROM events")]
        return [e["id"] for e in rows if e["session"] == session]

    def cpu(self):
        return {}

    def close(self):
        self.lab.close()
        self.temp.cleanup()


def percentile(values, fraction=.95):
    ordered = sorted(values)
    return ordered[math.ceil(len(ordered) * fraction) - 1] if ordered else None


def wait_ready(target, context, limit=30):
    deadline = time.monotonic() + limit
    for url in target.collectors.values():
        while True:
            try:
                if request(url + "/summary", "GET", target.read_token, context=context)[0] == 200:
                    break
            except (OSError, HTTPException, ValueError):
                pass
            if time.monotonic() > deadline:
                raise RuntimeError("a collector did not become ready")
            time.sleep(.1)


def reconcile(expected, acked, stored):
    distinct = set(stored)
    return dict(missing=sorted(expected - distinct), acked_missing=sorted(acked - distinct),
                unexpected=sorted(distinct - expected), duplicate_rows=len(stored) - len(distinct))


def send_one(task, ctx):
    index, rank, item = task
    urls, started = ctx["urls"], ctx["started"]
    due = started + index / ctx["rate"] if ctx["rate"] else started
    time.sleep(max(0, due - time.perf_counter()))
    begin, attempts, errors, hit, success, duplicate = time.perf_counter(), 0, [], False, False, False
    # Reads have one attempt, writes fall back to the other collector.
    for offset in range(len(urls) if item else 1):
        position = (rank + offset) % len(urls)
        attempts += 1
        try:
            status, data = request(urls[position] + ("/events" if item else "/summary"),
                                   "POST" if item else "GET",
                                   ctx["write_token"] if item else ctx["read_token"],
                                   item, timeout=1 if item else 2, context=ctx["tls"])
        except (OSError, HTTPException, ValueError) as error:
            errors.append(type(error).__name__)
            continue
        success = status in (200, 201) and (not item or data.get("id") == item["id"])
        if success:
            hit, duplicate = data.get("cache") == "hit", bool(data.get("duplicate"))
            break
        errors.append(f"HTTP{status}")
    end = time.perf_counter()
    return dict(index=index, mode="write" if item else "read", id=item["id"] if item else "",
                started_s=begin - started, completed_s=end - started, latency_ms=(end - begin) * 1000,
                success=int(success), attempts=attempts, collector=ctx["nodes"][position],
                cache_hit=int(hit), duplicate_response=int(duplicate), errors="|".join(errors))


def mixed_share(work, part, processes):
    """Deal out blocks of four (one write, three reads), so every process carries the same mix."""
    return [task for position, task in enumerate(work) if position // 4 % processes == part]


def drive(chunk, threads, ctx):
    """One generator process. perf_counter is system-wide on Windows and Linux, so 'started' is shared."""
    ctx = dict(ctx, tls=ssl.create_default_context(cafile=ctx["ca"]))
    with concurrent.futures.ThreadPoolExecutor(max_workers=threads) as pool:
        return list(pool.map(lambda task: send_one(task, ctx), chunk))


def run(target, name, count, workers, reads, rate=None, fault=None, processes=1, use=None, retain=False):
    """rate=None is closed-loop. fault=(stop_at_s, start_at_s) applies to collector-1.
    retain=True is the sender's own rule: an ACKed event stays spooled until a second VM holds it."""
    run_id = f"{dt.datetime.now(dt.timezone.utc):%Y%m%dT%H%M%S%fZ}-{name}"
    session, nodes = "run-" + uuid.uuid4().hex[:16], list(target.collectors)[:use]
    urls = [target.collectors[n] for n in nodes]
    tls = ssl.create_default_context(cafile=target.ca)
    spool = target.spools / f"{run_id}.db"
    sender = Sender(str(spool), urls, target.write_token, target.ca, retain=retain)

    work, writes = [], []
    for i in range(count):
        item = None
        if not reads or i % 4 == 0:
            item = dict(id=uuid.uuid4().hex, session=session, action="test", result="ok", at=now())
            writes.append(item)
        work.append((i, len(writes) - 1 if item else i - len(writes), item))
    # Everything is durable before the clock starts, so client fsync does not cap the measured RPS.
    with dbopen(spool) as db:
        db.executemany("INSERT INTO pending VALUES (?,?)", [(e["id"], pack(e)) for e in writes])

    wait_ready(target, tls)
    timeline, marks, fault_errors = [], {}, []
    generators = concurrent.futures.ProcessPoolExecutor(max_workers=processes) if processes > 1 else None
    if generators:
        list(generators.map(time.sleep, [.5] * processes))  # processes must exist before the clock starts
    cpu_before = target.cpu()
    if psutil:
        psutil.cpu_percent(None)
    started = time.perf_counter() + (.2 if generators else 0)

    def mark(step):
        marks[step] = time.perf_counter() - started
        timeline.append(dict(step=step, utc=now(), t_s=marks[step]))

    def inject():
        try:
            time.sleep(fault[0])
            mark("stop_requested")
            target.stop(nodes[0])
            mark("stopped")
            time.sleep(max(0, fault[1] - (time.perf_counter() - started)))
        except Exception as error:
            fault_errors.append(type(error).__name__)
        try:
            mark("start_requested")
            target.start(nodes[0])
            mark("started")
        except Exception as error:
            fault_errors.append(type(error).__name__)

    ctx = dict(urls=urls, nodes=nodes, started=started, rate=rate, ca=target.ca,
               write_token=target.write_token, read_token=target.read_token)

    mark("load_started")
    injector = threading.Thread(target=inject) if fault else None
    if injector:
        injector.start()
    if generators:
        parts = [generators.submit(drive, mixed_share(work, i, processes), workers // processes, ctx)
                 for i in range(processes)]
        rows = sorted((r for part in parts for r in part.result()), key=lambda r: r["index"])
        generators.shutdown()
    else:
        rows = drive(work, workers, ctx)
    load_s = max(r["completed_s"] for r in rows)
    mark("load_finished")
    client_cpu = psutil.cpu_percent(None) if psutil else None
    if injector:
        injector.join()
    cpu_after = target.cpu()

    acked = {r["id"] for r in rows if r["id"] and r["success"]}
    expected = {e["id"] for e in writes}
    before = reconcile(expected, acked, target.stored(session))
    if not retain:
        with dbopen(spool) as db:
            db.executemany("DELETE FROM pending WHERE id=?", [(i,) for i in acked])

    replay = []
    try:
        wait_ready(target, tls)
        mark("replay_started")
        for _ in range(3):
            batch = sender.drain()
            replay += batch
            if all(ok for ok, _ in batch):
                break
        mark("replay_finished")
        if retain:
            release_by = time.perf_counter() + 90
            while sender.spooled() and time.perf_counter() < release_by:
                time.sleep(1)
                sender.drain()
            mark("spool_released")
    except RuntimeError as error:
        fault_errors.append(str(error))
    stored = target.stored(session)
    after = reconcile(expected, acked | {e for e in expected if e in stored}, stored)
    with dbopen(spool) as db:
        pending = db.execute("SELECT count(*) FROM pending").fetchone()[0]

    ok = [r for r in rows if r["success"]]
    buckets = collections.Counter(int(r["completed_s"]) for r in ok)
    read_rows = [r for r in rows if r["mode"] == "read"]
    metrics = dict(
        run_id=run_id, name=name, environment=target.environment, collectors=len(nodes),
        requests=count, writes=len(writes), workers=workers, offered_rps=rate, generator_processes=processes,
        peak_rps=max(buckets.values(), default=0), avg_rps=len(ok) / load_s,
        p95_ms=percentile([r["latency_ms"] for r in rows]),
        p95_write_ms=percentile([r["latency_ms"] for r in rows if r["mode"] == "write"]),
        p95_read_ms=percentile([r["latency_ms"] for r in read_rows]),
        error_percent=100 * (count - len(ok)) / count,
        error_causes=dict(collections.Counter(r["errors"] for r in rows if not r["success"])),
        retries=sum(r["attempts"] - 1 for r in rows),
        cache_hit_percent=100 * sum(r["cache_hit"] for r in read_rows) / len(read_rows) if read_rows else None,
        duplicate_responses=sum(r["duplicate_response"] for r in rows),
        missing_before_replay=len(before["missing"]), missing_after_replay=len(after["missing"]),
        acked_missing=len(before["acked_missing"]), unexpected=len(after["unexpected"]),
        duplicate_rows=after["duplicate_rows"], replayed=sum(ok_ for ok_, _ in replay), spool_pending=pending,
        client_cpu_percent=client_cpu, fault_errors=fault_errors,
        node_cpu_percent={n: 100 * (1 - (cpu_after[n][1] - b[1]) / max(1, cpu_after[n][0] - b[0]))
                          for n, b in cpu_before.items()})
    misses = []
    if fault:
        stop, back = marks.get("stopped"), marks.get("started")
        if stop is not None:
            later = [r["completed_s"] for r in ok if r["started_s"] >= stop]
            # None means no request succeeded again; it must not be reported as zero.
            metrics["first_success_after_stop_s"] = min(later) - stop if later else None
            if later and min(later) - stop > 2:
                misses.append("first success > 2 s")
            if not later:
                misses.append("no success after stop")
        if back is not None and "replay_finished" in marks:
            metrics["outage_to_replay_complete_s"] = marks["replay_finished"] - marks["stop_requested"]
            metrics["restart_to_replay_complete_s"] = marks["replay_finished"] - marks["start_requested"]
        if metrics["error_percent"] > 1:
            misses.append("availability < 99%")
    else:
        if metrics["p95_ms"] > 2000:
            misses.append("p95 > 2000 ms")
        if metrics["error_percent"] > 1:
            misses.append("errors > 1%")
    metrics["retain_until_second_copy"] = retain
    # With retention an ACKed event may be absent before replay: the spool is what restores it.
    if retain and metrics["spool_pending"]:
        misses.append("spool not released")
    if metrics["missing_after_replay"] or metrics["duplicate_rows"] or (metrics["acked_missing"] and not retain):
        misses.append("missing or duplicate events")
    if fault_errors:
        misses.append("harness or injection error")
    metrics["slo_misses"] = misses
    ids = dict(session=session, sent=sorted(expected), acked=sorted(acked), stored=sorted(stored),
               before_replay=before, after_replay=after)
    return run_id, rows, metrics, ids, timeline


def backup_round(target, name, retain):
    """retain=True keeps ACKed events in the client spool until the next backup covers them."""
    run_id = f"{dt.datetime.now(dt.timezone.utc):%Y%m%dT%H%M%S%fZ}-{name}"
    session, urls = "run-" + uuid.uuid4().hex[:16], list(target.collectors.values())
    spool = target.spools / f"{run_id}.db"
    copy = target.spools / f"{run_id}.backup.db"
    sender = Sender(str(spool), urls, target.write_token, target.ca, retain=False)
    tls = ssl.create_default_context(cafile=target.ca)
    timeline, rows, groups, marks = [], [], {}, {}
    origin = time.perf_counter()

    def mark(step):
        marks[step] = time.perf_counter() - origin
        timeline.append(dict(step=step, utc=now(), t_s=marks[step]))

    def send(phase, count, pace=0):
        groups[phase] = dict(sent=[], acked=[])
        for index in range(count):
            item = dict(id=uuid.uuid4().hex, session=session, action="test", result="ok", at=now())
            sender.enqueue(item)
            tick = time.perf_counter()
            ok, attempts = sender.deliver(item, index % len(urls))
            rows.append(dict(phase=phase, index=index, id=item["id"], success=int(ok), attempts=attempts,
                             latency_ms=(time.perf_counter() - tick) * 1000))
            groups[phase]["sent"].append(item["id"])
            if ok:
                groups[phase]["acked"].append(item["id"])
                if retain and phase == "after_backup":
                    with dbopen(spool) as db:
                        db.execute("INSERT OR IGNORE INTO pending VALUES (?,?)", (item["id"], pack(item)))
            time.sleep(pace)

    wait_ready(target, tls)
    send("before_backup", 40)
    target.backup(copy)
    mark("backup_copied_to_pc")
    send("after_backup", 20, .25)
    mark("failure_started")
    target.lose_store()
    mark("store_stopped_and_data_lost")
    send("during_outage", 20)
    mark("restore_started")
    target.restore(copy)
    mark("store_started")
    wait_ready(target, tls)
    first = target.stored(session)
    mark("restored_and_readable")
    replay = sender.drain()
    mark("replay_finished")
    stored = target.stored(session)
    have, restored = set(stored), set(first)
    sent = {i for g in groups.values() for i in g["sent"]}
    acked = {i for g in groups.values() for i in g["acked"]}
    metrics = dict(
        run_id=run_id, name=name, environment=target.environment, retain_acked_until_backup=retain,
        sent=len(sent), acked_before_restore=len(acked),
        rpo_s=marks["failure_started"] - marks["backup_copied_to_pc"],
        rto_s=marks["replay_finished"] - marks["failure_started"],
        acked_missing_before_replay=len(acked - restored), acked_missing_after_replay=len(acked - have),
        missing_before_replay=len(sent - restored), missing_after_replay=len(sent - have),
        duplicate_rows=len(stored) - len(have), replayed=sum(ok for ok, _ in replay),
        missing_by_phase={p: len(set(g["sent"]) - have) for p, g in groups.items()})
    misses = []
    if metrics["rpo_s"] > 60:
        misses.append("RPO > 60 s")
    if metrics["rto_s"] > 15:
        misses.append("RTO > 15 s")
    if metrics["missing_after_replay"] or metrics["duplicate_rows"]:
        misses.append("missing or duplicate events")
    metrics["slo_misses"] = misses
    ids = dict(session=session, groups=groups, stored_after_restore=sorted(first), stored=sorted(stored),
               missing=sorted(sent - have))
    return run_id, rows, metrics, ids, timeline


def save(base, result):
    run_id, rows, metrics, ids, timeline = result
    folder = base / run_id
    folder.mkdir(parents=True)
    with (folder / "requests.csv").open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=rows[0])
        writer.writeheader()
        writer.writerows(rows)
    for name, data in (("metrics", metrics), ("ids", ids), ("timeline", timeline)):
        (folder / f"{name}.json").write_text(json.dumps(data, indent=2), encoding="utf-8")
    shown = ("peak_rps", "avg_rps", "p95_ms", "error_percent", "missing_before_replay",
             "missing_after_replay", "duplicate_rows", "spool_pending", "first_success_after_stop_s",
             "outage_to_replay_complete_s", "rpo_s", "rto_s", "acked_missing_before_replay",
             "acked_missing_after_replay", "client_cpu_percent")
    print(run_id, {k: round(v, 2) if isinstance(v, float) else v for k, v in metrics.items() if k in shown},
          "SLO misses:", metrics["slo_misses"] or "none", flush=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("stage", choices=("s1", "s2", "compare", "backup"))
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--config", type=Path)
    source.add_argument("--rehearsal", action="store_true")
    parser.add_argument("--out", type=Path)
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--round", type=int, default=1)
    parser.add_argument("--scale", type=float, default=1, help="shrinks the workload for rehearsals only")
    args = parser.parse_args()
    if args.config and args.scale != 1:
        parser.error("--scale is for rehearsals; school runs use the declared workload")
    if args.rehearsal and not args.out:
        parser.error("rehearsals need --out so they are not mixed with school evidence")
    base = args.out or ROOT / "evidence" / "school" / "raw"

    target = Rehearsal() if args.rehearsal else Remote(args.config)
    size = lambda n: max(8, int(n * args.scale))
    try:
        count = len(target.collectors)
        if args.stage == "s1":
            target.set_cache(0)
            events, rate = size(240), 10
            span = events / rate
            save(base, run(target, f"s1-c{count}", events, 8, reads=False, rate=rate,
                           fault=(span * .25, span * .65)))
        elif args.stage == "backup":
            target.set_cache(0)
            for retain in (False, True):
                label = "retain" if retain else "current"
                save(base, backup_round(target, f"backup-{label}-r{args.round}", retain))
        elif args.stage == "compare":
            if count < 2:
                parser.error("compare needs two deployed collectors")
            # Same deployment, same minutes: only the number of endpoints used, or the cache, differs.
            cases = [("normal", 0, 480, 4, 1), ("normal", 0, 480, 4, 2), ("surge", 0, 4800, 40, 1),
                     ("surge", 0, 4800, 40, 2), ("surge-cache", 2, 4800, 40, 1), ("surge-cache", 2, 4800, 40, 2)]
            if args.round % 2 == 0:
                cases.reverse()  # counterbalance drift and noisy neighbours
            for label, ttl, requests, workers, use in cases:
                target.set_cache(ttl)
                save(base, run(target, f"cmp-c{use}-{label}-r{args.round}", size(requests), workers, reads=True,
                               processes=4, use=use))
        else:
            for repeat in range(1, args.repeats + 1):
                # Collector count and cache are separate factors; only one changes between surge runs.
                for label, ttl, requests, workers in (("normal", 0, 480, 4), ("surge", 0, 4800, 40),
                                                      ("surge-cache", 2, 4800, 40)):
                    target.set_cache(ttl)
                    save(base, run(target, f"s2-c{count}-{label}-r{repeat}", size(requests), workers, reads=True))
    finally:
        try:
            target.set_cache(0)
        finally:
            target.close()


if __name__ == "__main__":
    main()
