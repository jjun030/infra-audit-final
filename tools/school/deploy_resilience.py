"""Second store on collector-2 and incremental backup on collector-1. Run after deploy.py and install_ops.py.

  python -I deploy_resilience.py

Creates no VM and changes no firewall rule: the replica's inbound rules are a separate script (open_replica_port.py).
A copy of the primary journal and of every replaced config stays on its VM under /root.
"""
import json
import sys
import time
from pathlib import Path

work = Path(__file__).resolve().parent
sys.path.insert(0, str(work))
import nodes  # noqa: E402

ips = nodes.addresses()
app = nodes.ROOT / "app"
stamp = time.strftime("%Y%m%d%H%M%S")
PRIMARY, REPLICA = f"https://{ips['store']}:9443", f"https://{ips['collector-2']}:9443"
COUNT = ("import sqlite3,sys; "
         "print(sqlite3.connect('file:'+sys.argv[1]+'?mode=ro',uri=True).execute('select count(*) from events').fetchone()[0])")
COPY = """import sqlite3, sys
source = sqlite3.connect('file:/var/lib/infra-audit/events.db?mode=ro', uri=True)
target = sqlite3.connect(sys.argv[1])
source.backup(target)
print('integrity', target.execute('pragma integrity_check').fetchone()[0],
      'rows', target.execute('select count(*) from events').fetchone()[0])"""


def out(role, *args, check=True, timeout=120):
    result = nodes.ssh(role, *args, check=check, timeout=timeout)
    return result.stdout.decode("utf-8", "replace").strip()


def put(role, data, path, mode="0644"):
    nodes.ssh(role, "sudo", "install", "-m", mode, "-o", "root", "-g", "root", "/dev/stdin", path, data=data)


def text(path):
    return path.read_bytes().replace(b"\r\n", b"\n")


def rows(role, path):
    return int(out(role, "sudo", "python3", "-c", COUNT, path))


def healthy(role, url):
    for _ in range(60):
        if nodes.ssh(role, "curl", "-fsS", "--max-time", "3", "--cacert", "/etc/infra-audit/ca.pem",
                     f"{url}/health", check=False).returncode == 0:
            return
        time.sleep(1)
    raise SystemExit(f"{role}: service did not become healthy")


local = {role: json.loads((work / "pki" / f"{role}.json").read_text()) for role in ips}
for role in ips:
    if json.loads(out(role, "sudo", "cat", "/etc/infra-audit/config.json")) != local[role]:
        print(role, "config on the VM differed from the local copy; the old one is saved before replacing")
    out(role, "sudo", "cp", "-p", "/etc/infra-audit/config.json", f"/root/auditlab-config-{stamp}.json")
print("primary safety copy:", out("store", "sudo", "python3", "-c", COPY, f"/root/auditlab-predeploy-{stamp}.db"))

configs = {role: dict(cfg) for role, cfg in local.items()}
configs["store"]["peers"] = [REPLICA]
for role in ("collector-1", "collector-2"):
    configs[role].update(store=PRIMARY, stores=[PRIMARY, REPLICA])
replica = dict(local["store"], bind=ips["collector-2"], peers=[PRIMARY],
               db="/var/lib/infra-audit-store/events.db")

replica_unit = (text(nodes.ROOT / "tools" / "infra-audit.service").decode()
                .replace("Audit collector or journal", "Audit journal replica")
                .replace("StateDirectory=infra-audit", "StateDirectory=infra-audit-store")
                .replace("/var/lib/infra-audit\n", "/var/lib/infra-audit-store\n")
                .replace("config.json:/etc/infra-audit/config.json", "config.json:/etc/infra-audit/replica.json"))
units = nodes.ROOT / "tools" / "systemd"
(units / "infra-audit-store.service").write_text(replica_unit, encoding="utf-8", newline="\n")

for role in ("store", "collector-1", "collector-2"):
    for name in ("service.py", "healthcheck.py"):
        put(role, text(app / name), f"/opt/infra-audit/{name}")

put("store", json.dumps(configs["store"]).encode(), "/etc/infra-audit/config.json", "0600")
out("store", "sudo", "systemctl", "restart", "infra-audit")
healthy("store", PRIMARY)
print("store: restarted with replication")

put("collector-2", json.dumps(replica).encode(), "/etc/infra-audit/replica.json", "0600")
put("collector-2", replica_unit.encode(), "/etc/systemd/system/infra-audit-store.service")
out("collector-2", "sudo", "systemctl", "daemon-reload")
began = time.monotonic()
out("collector-2", "sudo", "systemctl", "enable", "infra-audit-store")
out("collector-2", "sudo", "systemctl", "restart", "infra-audit-store")
healthy("collector-2", REPLICA)
while True:
    want = rows("store", "/var/lib/infra-audit/events.db")
    have = rows("collector-2", "/var/lib/infra-audit-store/events.db")
    if have >= want:
        break
    if time.monotonic() - began > 300:
        raise SystemExit(f"replica holds {have} of {want}")
    time.sleep(3)
print(f"replica: {have} of {want} rows after {time.monotonic() - began:.1f} s (upper bound, polled)")

for role in ("collector-1", "collector-2"):
    put(role, json.dumps(configs[role]).encode(), "/etc/infra-audit/config.json", "0600")
    out(role, "sudo", "systemctl", "restart", "infra-audit")
    healthy(role, f"https://{ips[role]}:8443")
    print(role + ": restarted with two stores")

put("collector-1", text(app / "backup.py"), "/opt/infra-audit/backup.py")
for suffix in ("service", "timer"):
    put("collector-1", text(units / f"auditlab-backup.{suffix}"), f"/etc/systemd/system/auditlab-backup.{suffix}")
out("collector-1", "sudo", "systemctl", "daemon-reload")
out("collector-1", "sudo", "systemctl", "start", "auditlab-backup.service", timeout=150)
out("collector-1", "sudo", "systemctl", "enable", "--now", "auditlab-backup.timer")
log = out("collector-1", "sudo", "journalctl", "-u", "auditlab-backup.service", "-n", "12", "--no-pager", "-o", "cat")
for line in log.splitlines():
    if line.startswith(("backup ok", "full copy ok", "ALERT")):
        print("collector-1:", line)
out("collector-2", "sudo", "systemctl", "disable", "--now", "auditlab-backup.timer", check=False)
print("collector-2: old backup timer off, its existing copies kept")

for role, cfg in configs.items():
    (work / "pki" / f"{role}.json").write_text(json.dumps(cfg))

for role, unit in (("store", "infra-audit"), ("collector-1", "infra-audit"), ("collector-2", "infra-audit"),
                   ("collector-2", "infra-audit-store"), ("collector-1", "auditlab-backup.timer")):
    print(f"auditlab-{role} {unit}:", out(role, "systemctl", "is-active", unit, check=False))
