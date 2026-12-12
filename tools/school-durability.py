"""Store-loss test of the real app path: app/sender.py plus the timer-driven backup on collector-2.

  python tools/school-durability.py --config CLIENT.json --round 1

Unlike 'school-experiment.py backup', nothing here edits the spool on the sender's behalf, and the
restore uses the copy that collector-2 made by itself.
"""
import argparse
import base64
import datetime as dt
import importlib.util
import json
import sqlite3
import ssl
import sys
import time
import uuid
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("school_experiment", ROOT / "tools" / "school-experiment.py")
school = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = school
spec.loader.exec_module(school)

parser = argparse.ArgumentParser()
parser.add_argument("--config", type=Path, required=True)
parser.add_argument("--round", type=int, default=1)
args = parser.parse_args()

target = school.Remote(args.config)
run_id = f"{dt.datetime.now(dt.timezone.utc):%Y%m%dT%H%M%S%fZ}-app-durability-r{args.round}"
session = "run-" + uuid.uuid4().hex[:16]
sender = school.Sender(str(target.spools / f"{run_id}.db"), list(target.collectors.values()),
                       target.write_token, target.ca)  # defaults, exactly as the app uses it
tls = ssl.create_default_context(cafile=target.ca)
rows, timeline, groups, marks = [], [], {}, {}
origin = time.perf_counter()


def mark(step, **extra):
    marks[step] = time.perf_counter() - origin
    timeline.append(dict(step=step, utc=school.now(), t_s=marks[step], **extra))


def send(phase, count):
    group = groups[phase] = dict(sent=[], acked=[])
    for index in range(count):
        item = dict(id=uuid.uuid4().hex, session=session, action="test", result="ok", at=school.now())
        sender.enqueue(item)
        tick = time.perf_counter()
        ok, attempts = sender.deliver(item, index % len(target.collectors))
        rows.append(dict(phase=phase, index=index, id=item["id"], success=int(ok), attempts=attempts,
                         latency_ms=(time.perf_counter() - tick) * 1000))
        group["sent"].append(item["id"])
        if ok:
            group["acked"].append(item["id"])


def latest_copy():
    script = "f=$(ls -1 /var/lib/private/auditlab-backup/events-*.db | tail -n 1); base64 -w0 \"$f\""
    data = base64.b64decode(target.ssh("collector-2", "sudo", "sh", "-c", script))
    path = target.spools / f"{run_id}.restore.db"
    path.write_bytes(data)
    with closing(sqlite3.connect(path)) as db:
        return path, {row[0] for row in db.execute("SELECT id FROM events")}


school.wait_ready(target, tls)
send("before_backup", 40)
deadline = time.monotonic() + 80
while True:  # wait for the timer; do not trigger the backup by hand
    copy, covered = latest_copy()
    if set(groups["before_backup"]["sent"]) <= covered:
        break
    if time.monotonic() > deadline:
        raise SystemExit("automatic backup did not cover the first batch in 80 s")
    time.sleep(2)
mark("automatic_backup_seen")
target.ssh("collector-2", "sudo", "systemctl", "stop", "auditlab-backup.timer")  # so the window is known
try:
    copy, covered = latest_copy()
    send("after_backup", 20)
    time.sleep(5)
    mark("failure_started")
    target.lose_store()
    mark("store_stopped_and_data_lost")
    send("during_outage", 20)
    mark("restore_started")
    target.restore(copy)
    school.wait_ready(target, tls)
    restored = set(target.stored(session))
    mark("restored_and_readable")
    sender.drain()
    mark("drain_finished")
    stored = target.stored(session)
    spool_before_next_backup = sender.spooled()
finally:
    target.ssh("collector-2", "sudo", "systemctl", "start", "auditlab-backup.timer")

deadline = time.monotonic() + 100
while sender.spooled() and time.monotonic() < deadline:
    time.sleep(5)
    sender.drain()
mark("spool_released_by_next_backup", remaining=sender.spooled())

sent = {i for g in groups.values() for i in g["sent"]}
acked = {i for g in groups.values() for i in g["acked"]}
have = set(stored)
metrics = dict(
    run_id=run_id, name=f"app-durability-r{args.round}", environment="school", sent=len(sent), acked=len(acked),
    rpo_s=marks["failure_started"] - marks["automatic_backup_seen"],
    rto_s=marks["drain_finished"] - marks["failure_started"],
    acked_missing_before_replay=len(acked - restored), acked_missing_after_replay=len(acked - have),
    missing_before_replay=len(sent - restored), missing_after_replay=len(sent - have),
    duplicate_rows=len(stored) - len(have), spool_before_next_backup=spool_before_next_backup,
    spool_after_next_backup=sender.spooled())
misses = []
if metrics["missing_after_replay"] or metrics["duplicate_rows"]:
    misses.append("missing or duplicate events")
if metrics["rto_s"] > 15:
    misses.append("RTO > 15 s")
if metrics["spool_after_next_backup"]:
    misses.append("spool not released")
metrics["slo_misses"] = misses
ids = dict(session=session, groups=groups, stored_after_restore=sorted(restored), stored=sorted(stored))
school.save(ROOT / "evidence" / "school" / "followup", (run_id, rows, metrics, ids, timeline))
print({k: metrics[k] for k in ("acked", "spool_before_next_backup", "spool_after_next_backup")})
