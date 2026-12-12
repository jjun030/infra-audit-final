"""Roll out the app and health timers, and write the unit files. deploy_resilience.py installs the backup."""
import sys
import time
from pathlib import Path

work = Path(__file__).resolve().parent
sys.path.insert(0, str(work))
import nodes  # noqa: E402

HARDENING = """DynamicUser=yes
NoNewPrivileges=yes
PrivateTmp=yes
ProtectSystem=strict
ProtectHome=yes
LoadCredential=config.json:/etc/infra-audit/config.json
"""
UNITS = {
    "auditlab-health.service": f"""[Unit]
Description=auditlab readiness check

[Service]
Type=oneshot
{HARDENING}ExecStart=/usr/bin/python3 -B /opt/infra-audit/healthcheck.py %d/config.json
""",
    "auditlab-health.timer": """[Unit]
Description=auditlab readiness check every 15 s

[Timer]
OnCalendar=*:*:0/15
AccuracySec=1s

[Install]
WantedBy=timers.target
""",
    "auditlab-backup.service": f"""[Unit]
Description=auditlab off-VM journal backup

[Service]
Type=oneshot
{HARDENING}StateDirectory=auditlab-backup
TimeoutStartSec=90
ExecStart=/usr/bin/python3 -B /opt/infra-audit/backup.py %d/config.json /var/lib/auditlab-backup
""",
    "auditlab-backup.timer": """[Unit]
Description=auditlab journal backup every 30 s

[Timer]
OnCalendar=*:*:0/30
AccuracySec=1s
Persistent=true

[Install]
WantedBy=timers.target
""",
}


def put(role, data, path):
    nodes.ssh(role, "sudo", "install", "-m", "0644", "-o", "root", "-g", "root", "/dev/stdin", path,
              data=data.replace(b"\r\n", b"\n"))


source = nodes.ROOT / "tools" / "systemd"
source.mkdir(exist_ok=True)
for name, text in UNITS.items():
    (source / name).write_text(text, encoding="utf-8", newline="\n")

roles = sorted(nodes.addresses(), reverse=True)  # store first
for role in roles:
    files = ["service.py", "healthcheck.py"]
    kinds = ["health"]
    for name in files:
        put(role, (nodes.ROOT / "app" / name).read_bytes(), f"/opt/infra-audit/{name}")
    for kind in kinds:
        for suffix in ("service", "timer"):
            put(role, UNITS[f"auditlab-{kind}.{suffix}"].encode(), f"/etc/systemd/system/auditlab-{kind}.{suffix}")
    nodes.ssh(role, "sudo", "systemctl", "daemon-reload")
    nodes.ssh(role, "sudo", "systemctl", "restart", "infra-audit")
    time.sleep(2)
    for kind in kinds:
        nodes.ssh(role, "sudo", "systemctl", "enable", "--now", f"auditlab-{kind}.timer")
    print("installed", role, "timers", kinds)

time.sleep(3)
for role in roles:
    print(f"[auditlab-{role}]")
    for kind in ("health",):
        unit = f"auditlab-{kind}.service"
        result = nodes.ssh(role, "sudo", "systemctl", "start", unit, check=False)
        line = nodes.ssh(role, "sudo", "journalctl", "-u", unit, "-n", "8", "--no-pager", "-o", "cat").stdout.decode()
        useful = [x for x in line.splitlines() if x.startswith(("OK", "ALERT", "backup ok")) or "Error" in x]
        print(f"  {unit} exit={result.returncode} {useful[-1] if useful else ''}")
