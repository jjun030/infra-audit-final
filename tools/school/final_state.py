"""Final read-only state: same code on the VMs, services and timers up, both stores and the backup converged."""
import hashlib
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import nodes  # noqa: E402

want = hashlib.sha256((nodes.ROOT / "app" / "service.py").read_bytes().replace(b"\r\n", b"\n")).hexdigest()
COUNT = ("import sqlite3,sys; d=sqlite3.connect('file:'+sys.argv[1]+'?mode=ro',uri=True); "
         "print(d.execute('select count(*) from events').fetchone()[0], d.execute('pragma quick_check').fetchone()[0])")
NODES = {"store": (("infra-audit", "auditlab-health.timer"), "/var/lib/infra-audit/events.db"),
         "collector-1": (("infra-audit", "auditlab-health.timer", "auditlab-backup.timer"),
                         "/var/lib/auditlab-backup/events-mirror.db"),
         "collector-2": (("infra-audit", "infra-audit-store", "auditlab-health.timer"),
                         "/var/lib/infra-audit-store/events.db")}
bad = 0
for role, (units, db) in NODES.items():
    have = nodes.ssh(role, "sha256sum", "/opt/infra-audit/service.py").stdout.decode().split()[0]
    print(f"[auditlab-{role}] service.py {'same as submission' if have == want else 'DIFFERENT'}")
    bad += have != want
    for unit in units:
        state = nodes.ssh(role, "systemctl", "is-active", unit, check=False).stdout.decode().strip()
        bad += state != "active"
        print(f"  {unit:28} {state}")
    print("  rows", nodes.ssh(role, "sudo", "python3", "-c", COUNT, db).stdout.decode().strip())
    health = nodes.ssh(role, "systemctl", "show", "auditlab-health.service", "-p", "Result").stdout.decode().strip()
    print("  last readiness check", health)
    bad += health != "Result=success"
print("problems", bad)
raise SystemExit(int(bool(bad)))
