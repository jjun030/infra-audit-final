"""Host firewall (ufw) rules of the five VPC VMs, applied by the operator and by nobody else.

  python -I firewall_vpc.py --check    # read-only: measured source of forwarded traffic, and the differences
  python -I firewall_vpc.py            # shows the differences and changes them only after "yes"

The tier ACLs (Terraform) are the outer boundary; these rules are the second layer on each VM.
"""
import re
import sys
from pathlib import Path

work = Path(__file__).resolve().parent
sys.path.insert(0, str(work))
import nodes  # noqa: E402

assert nodes.stack() == "vpc"
ips = nodes.addresses()
import settings  # noqa: E402

admin = settings.vpc_vars()["admin_cidr"].split("/")[0]
GATEWAY = {"app": "172.30.1.1", "data": "172.30.2.1"}
TIER = {"collector-1": "app", "collector-2": "app", "store": "data", "replica": "data", "backup": "data"}

# Which source address does a port-forwarded connection carry? Measured, not assumed.
seen = nodes.ssh("collector-1", "sh", "-c", "echo ${SSH_CLIENT%% *}").stdout.decode().strip()
forwarded = "vpn-exit" if seen == admin else "gateway" if seen in GATEWAY.values() else None
print("forwarded connections arrive from:", forwarded or "an unexpected address; stopping")
if forwarded is None:
    raise SystemExit(1)


def source_ip(label, role):
    return admin if label == "vpn-exit" else GATEWAY[TIER[role]] if label == "gateway" else ips[label]


WANTED = {role: {(22, forwarded)} for role in ips}
WANTED["collector-1"] |= {(8443, forwarded)}
WANTED["collector-2"] |= {(8443, forwarded)}
WANTED["store"] |= {(9443, r) for r in ("collector-1", "collector-2", "replica", "backup")}
WANTED["replica"] |= {(9443, r) for r in ("collector-1", "collector-2", "store", "backup")}

changes = []
for role, wanted in WANTED.items():
    status = nodes.ssh(role, "sudo", "ufw", "status").stdout.decode()
    if "Status: active" not in status:
        raise SystemExit(f"auditlab-vpc-{role}: ufw is not active, stopping")
    have = set()
    for port, source in re.findall(r"(?m)^(22|8443|9443)/tcp\s+ALLOW(?: IN)?\s+(\S+)", status):
        address = source.split("/")[0]
        label = ("vpn-exit" if address == admin else "gateway" if address == GATEWAY[TIER[role]] else
                 next((r for r, ip in ips.items() if ip == address), None))
        if label is None:
            raise SystemExit(f"auditlab-vpc-{role}: rule for {port} from an unknown source; stopping")
        have.add((int(port), label))
    changes += [("add", role, *rule) for rule in sorted(wanted - have)]
    changes += [("delete", role, *rule) for rule in sorted(have - wanted)]

print(f"host firewall differences: {len(changes)}")
for action, role, port, source in changes:
    print(f"  auditlab-vpc-{role}: {action} allow tcp/{port} from {source}")
if "--check" in sys.argv or not changes:
    raise SystemExit(0)
if input("type yes to apply exactly these: ").strip().lower() != "yes":
    raise SystemExit("cancelled, nothing changed")
for action, role, port, source in sorted(changes, key=lambda c: c[0] != "add"):  # add before delete: no lockout
    verb = ("delete", "allow") if action == "delete" else ("allow",)
    nodes.ssh(role, "sudo", "ufw", *verb, "from", source_ip(source, role), "to", "any", "port", str(port), "proto", "tcp")
    print("done:", action, role, port, source)
