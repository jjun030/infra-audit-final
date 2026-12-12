"""What the incremental backup moved per run, against the size of a full copy. Read-only."""
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import nodes  # noqa: E402

log = nodes.ssh("collector-1", "sudo", "journalctl", "-u", "auditlab-backup.service", "--since", "-30min",
                "--no-pager", "-o", "short-iso").stdout.decode()
runs = re.findall(r"(\S+) \S+ \S+ backup ok rows_received=(\d+) through=\d+ seconds=([\d.]+)", log)
for at, rows, seconds in runs:
    print(f"{at} rows {int(rows):>7} seconds {seconds}")
idle = sorted(float(s) for _, r, s in runs if r == "0")
busy = [(int(r), float(s)) for _, r, s in runs if r != "0"]
print("runs", len(runs), "idle", len(idle), "idle median seconds", idle[len(idle) // 2] if idle else None)
print("runs that carried rows", len(busy), "unreachable-source alerts", log.count("ALERT backup source unreachable"))
MEASURE = """import contextlib, glob, json, os, sqlite3
d = '/var/lib/auditlab-backup/'
with contextlib.closing(sqlite3.connect('file:' + d + 'events-mirror.db?mode=ro', uri=True)) as db:
    rows, body = db.execute('select count(*), sum(length(id) + length(body) + 30) from events').fetchone()
print('mirror rows', rows, 'estimated transfer bytes per row', round(body / rows))
for path in sorted(glob.glob(d + 'full-*.db')):
    print('full copy', os.path.basename(path), os.path.getsize(path))"""
print(nodes.ssh("collector-1", "sudo", "python3", "-c", MEASURE).stdout.decode().strip())
