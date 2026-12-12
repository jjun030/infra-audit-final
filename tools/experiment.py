"""Run the isolated Windows scenarios. Runtime keys and databases stay outside evidence."""
import concurrent.futures
import csv
from contextlib import closing
import json
import math
import hashlib
import os
from pathlib import Path
import secrets
import shutil
import socket
import sqlite3
import ssl
import subprocess
import sys
import tempfile
import time
import uuid

try:
    import psutil  # CPU sampling in s1/s2 only; Lab and the two-path test run without it (python -I on Windows)
except ImportError:
    psutil = None

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from sender import Sender
from service import now, request


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def event(action="test", session="benchmark"):
    return dict(id=uuid.uuid4().hex, session=session, action=action, result="ok", at=now())


class Lab:
    def __init__(self, work):
        self.work = Path(work)
        self.db = self.work / "events.db"
        self.openssl = shutil.which("openssl")
        if not self.openssl and os.name == "nt":
            for directory in (os.environ.get("ProgramFiles"), os.environ.get("LOCALAPPDATA")):
                if not directory:
                    continue
                for relative in ("Git/usr/bin", "Git/ucrt64/bin", "Programs/Git/usr/bin", "OpenSSL-Win64/bin"):
                    candidate = Path(directory) / relative / "openssl.exe"
                    if candidate.is_file():
                        self.openssl = str(candidate)
                        break
                if self.openssl:
                    break
        if not self.openssl:
            raise FileNotFoundError("OpenSSL 실행 파일을 찾을 수 없습니다.")
        self.cert, self.key = self.work / "tls.pem", self.work / "key.pem"
        self.tokens = {name: secrets.token_hex(24) for name in ("read", "write", "upstream_read", "upstream_write",
                                                                  "replication", "backup")}
        self.urls = {name: f"https://127.0.0.1:{free_port()}" for name in ("store", "a", "b")}
        self.procs = {}
        tls_config = self.work / "lab-tls.cnf"
        tls_config.write_text("[req]\ndistinguished_name=dn\n[dn]\nCN=127.0.0.1\n"
                              "[extensions]\nsubjectAltName=IP:127.0.0.1\nbasicConstraints=CA:TRUE\n",
                              encoding="ascii")
        subprocess.run([self.openssl, "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
                        "-subj", "/CN=127.0.0.1", "-config", tls_config, "-extensions", "extensions",
                        "-keyout", self.key, "-out", self.cert], check=True, capture_output=True)
        self.tls = ssl.create_default_context(cafile=str(self.cert))

    def start(self, name, ttl=0, *, peers=(), stores=()):
        is_store = name in ("store", "replica")
        cfg = dict(role="store" if is_store else "collector", bind="127.0.0.1",
                   port=int(self.urls[name].rsplit(":", 1)[1]), db=str(self.work / "replica.db" if name == "replica" else self.db), ca=str(self.cert),
                   cert=str(self.cert), key=str(self.key), store=self.urls["store"],
                   heartbeat_timeout=30, cache_ttl=ttl, **self.tokens)
        for mode in ("read", "write"):
            cfg[mode + "_token"] = self.tokens["upstream_" + mode if is_store else mode]
        if stores:
            cfg["stores"] = list(stores)
        if is_store:
            cfg.update(replication_token=self.tokens["replication"], backup_token=self.tokens["backup"])
            if peers:
                cfg.update(peers=list(peers), sync_interval=0.25)
        config = self.work / (name + ".json")
        config.write_text(json.dumps(cfg))
        proc = subprocess.Popen([sys.executable, "app/service.py", config])
        self.procs[name] = proc
        for _ in range(100):
            if proc.poll() is not None:
                raise RuntimeError(f"{name} exited {proc.returncode}")
            try:
                if request(self.urls[name] + "/health", "GET", "", context=self.tls)[0] == 200:
                    return
            except OSError:
                time.sleep(.05)
        raise RuntimeError(f"{name} startup timed out")

    def stop(self, name):
        if name in self.procs:
            proc = self.procs.pop(name)
            proc.terminate()
            proc.wait(10)

    def close(self):
        for name in list(self.procs):
            self.stop(name)

    def sender(self, names, spool):
        return Sender(str(self.work / spool), [self.urls[n] for n in names], self.tokens["write"], str(self.cert), retain=False)

    def ids(self):
        with closing(sqlite3.connect(self.db)) as db:
            return [row[0] for row in db.execute("SELECT id FROM events ORDER BY id")]

    def summary(self, name, token="read"):
        return request(self.urls[name] + "/summary", "GET", self.tokens[token], context=self.tls)


def phase(lab, name, workload, workers, names, samples, timeline, stop_a=False, cache=0):
    lab.start("a", cache)
    if "b" in names:
        lab.start("b", cache)
    out = []
    sampler = [psutil.Process(p.pid) for p in lab.procs.values()]
    cpu = lambda: sum(p.cpu_times().user + p.cpu_times().system for p in sampler)
    rss = lambda: sum(p.memory_info().rss for p in sampler)
    initial_cpu, peak_rss = cpu(), rss()
    started = time.perf_counter()
    if stop_a:
        # Include the injected failure in the timeline, but sample surviving processes.
        lab.stop("a")
        timeline.append(dict(step=name + "_collector_a_terminated", utc=now()))
        sampler = [psutil.Process(p.pid) for p in lab.procs.values()]
        initial_cpu = cpu()
    sender = lab.sender(names, name + ".db")
    write_ranks = {index: rank for rank, index in enumerate(
        i for i, (mode, _) in enumerate(workload) if mode == "write")}

    def perform(index_op):
        index, (mode, item) = index_op
        tick = time.perf_counter()
        if mode == "write":
            sender.enqueue(item)
            ok, attempts = sender.deliver(item, 0 if stop_a else write_ranks[index] % len(names))
            eid, hit = item["id"], False
        else:
            attempts, eid = 1, ""
            try:
                status, response = lab.summary(names[index % len(names)])
                ok, hit = status == 200, response.get("cache") == "hit"
            except OSError:
                ok, hit = False, False
        return dict(phase=name, index=index, mode=mode, id=eid, success=int(ok), attempts=attempts,
                    cache_hit=int(hit), latency_ms=(time.perf_counter()-tick)*1000,
                    completed_s=time.perf_counter()-started)

    timeline.append(dict(step=name + "_start", utc=now()))
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
        futures = [pool.submit(perform, task) for task in enumerate(workload)]
        for future in concurrent.futures.as_completed(futures):
            out.append(future.result())
            peak_rss = max(peak_rss, rss())
    ended = time.perf_counter()
    before_replay = set(lab.ids())
    expected = {item["id"] for mode, item in workload if mode == "write"}
    lost = expected - before_replay
    replay = []
    if stop_a:
        lab.start("a")
        replay_start = time.perf_counter()
        replay = sender.drain()
        recovery = (time.perf_counter()-started)*1000
        timeline.append(dict(step=name + "_a_restarted_and_replayed", utc=now(), replay_count=len(replay),
                             replay_ms=(time.perf_counter()-replay_start)*1000))
    else:
        recovery = None
        if name in ("surge", "scaled"):
            probe_start = time.perf_counter()
            timeline.append(dict(step=name + "_post_load_probe_started", utc=now()))
            for endpoint in names:
                assert lab.summary(endpoint)[0] == 200
            replay = sender.drain()
            recovery = (time.perf_counter() - probe_start) * 1000
            timeline.append(dict(step=name + "_post_load_probe_completed", utc=now(),
                                 replay_count=len(replay), replay_acked=sum(ok for ok, _ in replay)))
    stored = lab.ids()
    timeline.append(dict(step=name + "_done", utc=now()))
    n = len(out)
    latencies = sorted(row["latency_ms"] for row in out)
    buckets = {}
    for row in out:
        if row["success"]:
            bucket = int(row["completed_s"])
            buckets[bucket] = buckets.get(bucket, 0) + 1
    metrics = dict(requests=n, workers=workers, peak_rps=max(buckets.values(), default=0),
                   p95_ms=latencies[math.ceil(n*.95)-1], error_percent=100*sum(not r["success"] for r in out)/n,
                   cpu_percent=100*(cpu()-initial_cpu)/(ended-started), rss_mib=peak_rss/1048576,
                   retries=sum(r["attempts"]-1 for r in out), replay_attempts=sum(n for _, n in replay), cache_hit_percent=100*sum(r["cache_hit"] for r in out)/max(1, sum(r["mode"]=="read" for r in out)),
                   missing_before_replay=len(lost), missing_after_replay=len(expected-set(stored)),
                   duplicate_rows=len(stored)-len(set(stored)), recovery_ms=recovery,
                   first_success_ms=1000*min((r["completed_s"] for r in out if r["success"]), default=0))
    samples.extend(out)
    lab.stop("a")
    lab.stop("b")
    return metrics, dict(expected=sorted(expected), missing_before_replay=sorted(lost), stored=stored)


def recovery(lab, timeline):
    lab.start("a")
    sender = lab.sender(["a"], "recovery.db")
    baseline = event()
    sender.enqueue(baseline)
    assert sender.deliver(baseline)[0]
    backup = lab.work / "backup.db"
    with closing(sqlite3.connect(lab.db)) as src, closing(sqlite3.connect(backup)) as dest:
        src.backup(dest)
    backup_time = time.perf_counter()
    timeline.append(dict(step="backup_committed", utc=now()))
    time.sleep(.25)
    after = event()
    sender.enqueue(after)
    assert sender.deliver(after)[0]
    # Simulate an acknowledgement received just before the sender crashes.
    pending = event()
    sender.enqueue(pending)
    try:
        def crash(_):
            raise RuntimeError("acknowledged before spool removal")
        sender.deliver(pending, acknowledged=crash)
    except RuntimeError:
        pass
    assert sender.drain() == [(True, 1)]
    assert lab.ids().count(pending["id"]) == 1
    failure = time.perf_counter()
    lab.stop("store")
    timeline.append(dict(step="store_terminated", utc=now()))
    outage = event()
    sender.enqueue(outage)
    assert sender.deliver(outage) == (False, 1)
    assert request(lab.urls["a"] + "/summary", "GET", lab.tokens["read"],
                   timeout=4, context=lab.tls)[0] == 503
    for suffix in ("", "-wal", "-shm"):
        Path(str(lab.db) + suffix).unlink(missing_ok=True)
    shutil.copyfile(backup, lab.db)
    lab.start("store")
    assert sender.drain() == [(True, 1)]
    assert lab.summary("a")[0] == 200
    retained = set(lab.ids())
    assert baseline["id"] in retained and outage["id"] in retained
    timeline.append(dict(step="store_restored_and_queue_replayed", utc=now()))
    metrics = dict(rpo_s=failure-backup_time, rto_s=time.perf_counter()-failure,
                   acknowledged_missing=len({after["id"], pending["id"]}-retained),
                   outage_replayed=int(outage["id"] in retained), deduplicated=1)
    lab.stop("a")
    return metrics, dict(backup_event=baseline["id"], after_backup=[after["id"],pending["id"]],
                         outage_event=outage["id"], restored=sorted(retained))


def agent_task(lab, timeline, session):
    lab.start("a")
    lab.start("b")
    sender = lab.sender(["a", "b"], "agent.db")
    # This command is invoked by the coding agent to check the actual dashboard fixture.
    fixture = Path("app/dashboard.html").read_text(encoding="utf-8")
    assert "/summary" in fixture
    item = event(action="read_fixture", session=session)
    sender.enqueue(item)
    assert sender.deliver(item)[0]
    assert item["id"] in lab.ids()
    with closing(sqlite3.connect(lab.db)) as db:
        received = json.loads(db.execute("SELECT body FROM events WHERE id=?", (item["id"],)).fetchone()[0])
    assert received == item
    assert lab.summary("b")[0] == 200
    assert lab.summary("b", "write")[0] == 403
    status, _ = request(lab.urls["a"]+"/events", "POST", lab.tokens["read"], item, context=lab.tls)
    assert status == 403
    status, _ = request(lab.urls["a"]+"/events", "POST", lab.tokens["write"], dict(item, extra="private"), context=lab.tls)
    assert status == 400
    timeline.append(dict(step="agent_fixture_checked_and_persisted", utc=now()))
    return dict(agent_event=1, forbidden_cross_role=2, rejected_fields=1), received


def main():
    stage = sys.argv[1]
    output = Path(sys.argv[2])
    output.mkdir(parents=True, exist_ok=False)
    Path(".work").mkdir(exist_ok=True)
    timeline, samples, metrics, ids = [], [], {}, {}
    with tempfile.TemporaryDirectory(dir=".work", prefix="lab-") as work:
        lab = Lab(Path(work).resolve())
        try:
            initial = time.perf_counter()
            lab.start("store")
            timeline.append(dict(step="store_started", utc=now()))
            if stage == "s1":
                workset = [("write", event()) for _ in range(24)]
                for name, endpoints in (("single", ["a"]), ("failover", ["a", "b"])):
                    metrics[name], ids[name] = phase(lab, name, workset, 4, endpoints, samples, timeline, stop_a=True)
                    lab.stop("store")
                    lab.db.unlink()
                    lab.start("store")
            elif stage == "s2":
                high = [("write", event()) if i%4 == 0 else ("read", None) for i in range(480)]
                for name, load, workers, endpoints, ttl in (("normal", high[:48], 4, ["a"], 0),
                        ("surge", high, 40, ["a"], 0), ("scaled", high, 40, ["a", "b"], 2)):
                    metrics[name], ids[name] = phase(lab, name, load, workers, endpoints, samples, timeline, cache=ttl)
                    lab.stop("store")
                    lab.db.unlink()
                    lab.start("store")
            elif stage == "backup":
                metrics["backup"], ids["backup"] = recovery(lab, timeline)
            else:
                metrics["agent"], ids["agent"] = agent_task(lab, timeline, "codex-" + hashlib.sha256(os.environ["CODEX_SESSION_ID"].encode()).hexdigest()[:24])
                metrics["agent"]["fresh_setup_and_verified_s"] = time.perf_counter()-initial
        finally:
            lab.close()
    if samples:
        with (output/"requests.csv").open("w", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=samples[0])
            writer.writeheader()
            writer.writerows(samples)
    for name, data in (("metrics", metrics), ("ids", ids), ("timeline", timeline)):
        (output/(name+".json")).write_text(json.dumps(data, indent=2))
    for phase_name, values in metrics.items():
        for metric in ("peak_rps", "p95_ms", "error_percent", "missing_after_replay", "rpo_s", "rto_s", "agent_event"):
            if metric in values:
                print(f"EVIDENCE {phase_name}_{metric}={values[metric]:.3f}")


if __name__ == "__main__":
    main()





