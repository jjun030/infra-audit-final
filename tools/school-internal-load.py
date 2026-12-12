"""10x load from inside the school network, through the temporary auditlab-loadgen VM.

  python tools/school-internal-load.py prepare|cleanup --config CLIENT.json
  python tools/school-internal-load.py run --config CLIENT.json --store Small|Medium --round N

prepare opens 8443 on both collectors for the generator only; cleanup removes that rule again.
"""
import argparse
import collections
import datetime as dt
import importlib.util
import json
import ssl
import subprocess
import sys
import time
import uuid
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("school_experiment", ROOT / "tools" / "school-experiment.py")
school = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = school
spec.loader.exec_module(school)
REMOTE_DIR = "/home/ubuntu/loadgen"


def generator():
    state = json.loads((ROOT / "terraform" / "loadgen" / "terraform.tfstate").read_text())
    found = [i["attributes"] for r in state["resources"] if r["mode"] == "managed" for i in r["instances"]]
    if len(found) != 1 or found[0]["name"] != "auditlab-loadgen":
        raise SystemExit("auditlab-loadgen is not in its state")
    return found[0]["ip_address"]


def ssh(target, host, remote, data=b"", first=False):
    cfg = target.cfg["ssh"]
    command = ["ssh", "-i", cfg["key"], "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes", "-o", "ConnectTimeout=8",
               "-o", f"StrictHostKeyChecking={'accept-new' if first else 'yes'}",
               "-o", f"UserKnownHostsFile={cfg['known_hosts']}.loadgen", f"ubuntu@{host}", remote]
    return subprocess.run(command, input=data, capture_output=True, timeout=300)


def prepare(target, host):
    for _ in range(50):
        result = ssh(target, host, "cloud-init status --wait", first=True)
        if result.returncode == 0:
            break
        time.sleep(5)
    else:
        raise SystemExit("loadgen did not become ready")
    for source, name in ((ROOT / "tools" / "loadgen-agent.py", "agent.py"), (ROOT / "app" / "service.py", "service.py")):
        result = ssh(target, host, f"mkdir -p {REMOTE_DIR} && cat > {REMOTE_DIR}/{name}", source.read_bytes())
        if result.returncode:
            raise SystemExit("upload failed")
    for node in target.collectors:
        target.ssh(node, "sudo", "ufw", "allow", "from", host, "to", "any", "port", "8443", "proto", "tcp")
        print("allowed loadgen -> 8443 on", node)
    print("loadgen ready")


def cleanup(target, host):
    for node in target.collectors:
        target.ssh(node, "sudo", "ufw", "delete", "allow", "from", host, "to", "any", "port", "8443", "proto", "tcp")
        left = host in target.ssh(node, "sudo", "ufw", "status")
        print("removed loadgen rule on", node, "still present:", left)


def measure(target, host, name, use, count=4800, workers=40):
    run_id = f"{dt.datetime.now(dt.timezone.utc):%Y%m%dT%H%M%S%fZ}-{name}"
    session, nodes = "run-" + uuid.uuid4().hex[:16], list(target.collectors)[:use]
    work, writes = [], []
    for i in range(count):
        item = None
        if i % 4 == 0:
            item = dict(id=uuid.uuid4().hex, session=session, action="test", result="ok", at=school.now())
            writes.append(item)
        work.append((i, len(writes) - 1 if item else i - len(writes), item))
    school.wait_ready(target, ssl.create_default_context(cafile=target.ca))
    job = dict(work=work, workers=workers, processes=4, urls=[target.collectors[n] for n in nodes],
               write=target.write_token, read=target.read_token, ca=Path(target.ca).read_text())
    timeline = [dict(step="remote_load_requested", utc=school.now(), t_s=0)]
    tick = time.perf_counter()
    before = target.cpu()
    result = ssh(target, host, f"cd {REMOTE_DIR} && python3 -B agent.py", json.dumps(job).encode())
    after = target.cpu()
    if result.returncode:
        raise SystemExit("remote generator failed: " + result.stderr.decode("utf-8", "replace")[-300:].replace(host, "<loadgen>"))
    timeline.append(dict(step="remote_load_returned", utc=school.now(), t_s=time.perf_counter() - tick))
    output = json.loads(result.stdout)
    rows = output["rows"]
    ok = [r for r in rows if r["success"]]
    expected = {e["id"] for e in writes}
    acked = {r["id"] for r in rows if r["id"] and r["success"]}
    stored = target.stored(session)
    outcome = school.reconcile(expected, acked, stored)
    buckets = collections.Counter(int(r["completed_s"]) for r in ok)
    # The CPU window around the remote call is longer than the load itself; scale it to the load.
    load_s = max(r["completed_s"] for r in rows)
    reads = [r for r in rows if r["mode"] == "read"]
    metrics = dict(
        run_id=run_id, name=name, environment="school-internal", collectors=use, requests=count, writes=len(writes),
        workers=workers, generator_processes=4, peak_rps=max(buckets.values(), default=0), avg_rps=len(ok) / load_s,
        load_s=load_s, p95_ms=school.percentile([r["latency_ms"] for r in rows]),
        p95_write_ms=school.percentile([r["latency_ms"] for r in rows if r["mode"] == "write"]),
        p95_read_ms=school.percentile([r["latency_ms"] for r in reads]),
        error_percent=100 * (count - len(ok)) / count,
        error_causes=dict(collections.Counter(r["errors"] for r in rows if not r["success"])),
        cache_hit_percent=100 * sum(r["cache_hit"] for r in reads) / len(reads),
        replayed=output["replayed"], missing_after_replay=len(outcome["missing"]),
        missing_before_replay=len(expected - acked), duplicate_rows=outcome["duplicate_rows"],
        acked_missing=len(outcome["acked_missing"]), client_cpu_percent=output["cpu"],
        node_cpu_seconds={n: ((after[n][0] - b[0]) - (after[n][1] - b[1])) / 100 for n, b in before.items()},
        node_cpu_window_s=timeline[-1]["t_s"])
    misses = []
    if metrics["p95_ms"] > 2000:
        misses.append("p95 > 2000 ms")
    if metrics["error_percent"] > 1:
        misses.append("errors > 1%")
    if metrics["missing_after_replay"] or metrics["duplicate_rows"]:
        misses.append("missing or duplicate events")
    metrics["slo_misses"] = misses
    ids = dict(session=session, sent=sorted(expected), acked=sorted(acked), stored=sorted(stored))
    school.save(ROOT / "evidence" / "school" / "followup", (run_id, rows, metrics, ids, timeline))
    print("   node CPU busy seconds / load seconds",
          {n: f"{v:.1f}/{load_s:.1f}" for n, v in metrics["node_cpu_seconds"].items()}, flush=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("prepare", "run", "cleanup"))
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--store", choices=("Small", "Medium"), default="Small")
    parser.add_argument("--round", type=int, default=1)
    parser.add_argument("--variant", choices=("scan", "totals"), default="scan", help="how /summary is computed")
    args = parser.parse_args()
    target, host = school.Remote(args.config), generator()
    for url in target.collectors.values():
        assert urlsplit(url).hostname != host
    if args.action != "run":
        (prepare if args.action == "prepare" else cleanup)(target, host)
        return
    cases = [(0, 1), (0, 2), (2, 1), (2, 2)]
    if args.round % 2 == 0:
        cases.reverse()
    try:
        for ttl, use in cases:
            target.set_cache(ttl)
            label = "surge-cache" if ttl else "surge"
            measure(target, host, f"internal-{args.store.lower()}-{args.variant}-c{use}-{label}-r{args.round}", use)
    finally:
        target.set_cache(0)


if __name__ == "__main__":
    main()
