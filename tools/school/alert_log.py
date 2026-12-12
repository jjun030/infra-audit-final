import sys
from pathlib import Path
work = Path(__file__).resolve().parent
sys.path.insert(0, str(work))
import nodes
for role in sorted(nodes.addresses(), reverse=True):
    text = nodes.ssh(role, "sudo", "journalctl", "-u", "auditlab-health.service", "--since", "-25min", "--no-pager", "-o", "short-iso").stdout.decode()
    alerts = [l for l in text.splitlines() if "ALERT" in l]
    print(f"[auditlab-{role}] alerts={len(alerts)}")
    for line in alerts[:7]:
        print("  " + line[:150])