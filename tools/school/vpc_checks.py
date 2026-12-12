"""After the move to the VPC: services, the restored IDs on all three copies, and which paths are open or refused.

  python -I vpc_checks.py BACKUP.db
"""
import contextlib
import json
import socket
import sqlite3
import sys
from pathlib import Path

work = Path(__file__).resolve().parent
sys.path.insert(0, str(work))
import nodes  # noqa: E402

assert nodes.stack() == "vpc"
ips, public = nodes.addresses(), nodes.public_addresses()
bad = 0
UNITS = {"store": ("infra-audit", "auditlab-health.timer"), "replica": ("infra-audit", "auditlab-health.timer"),
         "collector-1": ("infra-audit", "auditlab-health.timer"), "collector-2": ("infra-audit", "auditlab-health.timer"),
         "backup": ("auditlab-backup.timer",)}
for role, units in UNITS.items():
    states = [nodes.ssh(role, "systemctl", "is-active", u, check=False).stdout.decode().strip() for u in units]
    mtu = nodes.ssh(role, "cat", "/sys/class/net/ens3/mtu").stdout.decode().strip()
    bad += any(s != "active" for s in states)
    print(f"auditlab-vpc-{role:12} {' '.join(f'{u}={s}' for u, s in zip(units, states))} mtu={mtu}", flush=True)

with contextlib.closing(sqlite3.connect(work / sys.argv[1])) as db:
    restored = {row[0] for row in db.execute("SELECT id FROM events")}
HAVE = """import json, sqlite3, sys
db = sqlite3.connect('file:' + sys.argv[1] + '?mode=ro', uri=True)
ids = [r[0] for r in db.execute('select id from events')]
print(json.dumps([len(ids), len(set(ids)), sorted(set(json.load(sys.stdin)) - set(ids))[:5]]))"""
for label, role, path in (("primary", "store", "/var/lib/infra-audit/events.db"),
                          ("replica", "replica", "/var/lib/infra-audit/events.db"),
                          ("backup", "backup", "/var/lib/auditlab-backup/events-mirror.db")):
    rows, distinct, missing = json.loads(nodes.ssh(role, "sudo", "python3", "-c", HAVE, path,
                                                   data=json.dumps(sorted(restored)).encode(), timeout=120).stdout)
    bad += bool(missing) or rows != distinct
    print(f"{label:8} rows {rows} duplicates {rows - distinct} PC-backup ids missing {len(missing)}", flush=True)

PROBE = """import socket, sys
try:
    socket.create_connection((sys.argv[1], int(sys.argv[2])), 4).close(); print('open')
except OSError as error:
    print('refused-or-dropped', type(error).__name__)"""
CASES = (("operator-pc", public["app"], "app public", 8443, True), ("operator-pc", public["app"], "app public", 8444, True),
         ("operator-pc", public["data"], "data public", 2203, True), ("operator-pc", public["data"], "data public", 9443, False),
         ("operator-pc", ips["store"], "store private", 9443, False),
         ("collector-1", ips["store"], "store", 9443, True), ("collector-2", ips["replica"], "replica", 9443, True),
         ("backup", ips["store"], "store", 9443, True), ("store", ips["replica"], "replica", 9443, True),
         ("collector-1", ips["store"], "store", 22, False), ("store", ips["collector-1"], "collector-1", 8443, False),
         ("backup", ips["collector-2"], "collector-2", 8443, False), ("collector-2", ips["collector-1"], "collector-1", 8443, False),
         ("store", ips["replica"], "replica", 22, False), ("collector-1", ips["backup"], "backup", 22, False))
wrong = 0
for source, host, label, port, allowed in CASES:
    if source == "operator-pc":
        try:
            socket.create_connection((host, port), 4).close()
            result = "open"
        except OSError as error:
            result = "refused-or-dropped " + type(error).__name__
    else:
        result = nodes.ssh(source, "python3", "-c", PROBE, host, str(port)).stdout.decode().strip()
    ok = (result == "open") == allowed
    wrong += not ok
    print(f"{source:12} -> {label:14} tcp/{port:<5} expect {'open' if allowed else 'deny':4} got {result}"
          f"{'' if ok else '  MISMATCH'}", flush=True)
print("paths", len(CASES), "mismatches", wrong, "| problems", bad)
raise SystemExit(int(bool(wrong or bad)))
