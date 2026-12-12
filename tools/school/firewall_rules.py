"""The app-port firewall rules, applied by the operator and by nobody else.

  python -I firewall_rules.py --check    # read-only: what differs from the least-privilege set
  python -I firewall_rules.py            # shows the difference, changes it only after "yes"

Desired: 8443 from the VPN exit on the collectors; 9443 only between the assignment VMs.
"""
import re
import socket
import sys
from pathlib import Path

work = Path(__file__).resolve().parent
sys.path.insert(0, str(work))
import nodes  # noqa: E402

ips = nodes.addresses()
admin = re.search(r'(?m)^admin_cidr\s*=\s*"([^"/]+)', (work / "school.tfvars").read_text()).group(1)
sources = dict(ips, **{"vpn-exit": admin})
WANTED = {"store": {(9443, "collector-1"), (9443, "collector-2")},
          "collector-1": {(8443, "vpn-exit")},
          "collector-2": {(8443, "vpn-exit"), (9443, "store"), (9443, "collector-1")}}
changes = []
for role, wanted in WANTED.items():
    status = nodes.ssh(role, "sudo", "ufw", "status").stdout.decode()
    if "Status: active" not in status:
        raise SystemExit(f"auditlab-{role}: ufw is not active, stopping")
    have = set()
    for port, source in re.findall(r"(?m)^(8443|9443)/tcp\s+ALLOW(?: IN)?\s+(\S+)", status):
        label = next((name for name, ip in sources.items() if source.split("/")[0] == ip), None)
        if label is None:
            raise SystemExit(f"auditlab-{role}: a rule for {port} from an unknown source; stopping")
        have.add((int(port), label))
    changes += [("add", role, *rule) for rule in sorted(wanted - have)]
    changes += [("delete", role, *rule) for rule in sorted(have - wanted)]

print(f"app-port firewall differences: {len(changes)}")
for action, role, port, source in changes:
    print(f"  auditlab-{role}: {action} allow tcp/{port} from {source}")
if "--check" in sys.argv or not changes:
    raise SystemExit(0)
if input("type yes to apply exactly these: ").strip().lower() != "yes":
    raise SystemExit("cancelled, nothing changed")
for action, role, port, source in changes:
    verb = ("delete", "allow") if action == "delete" else ("allow",)
    nodes.ssh(role, "sudo", "ufw", *verb, "from", sources[source], "to", "any", "port", str(port), "proto", "tcp")
    print("done:", action, role, port, source)
try:
    socket.create_connection((ips["store"], 9443), 4).close()
    print("operator PC -> store 9443: STILL OPEN")
except OSError as error:
    print("operator PC -> store 9443: blocked", type(error).__name__)
