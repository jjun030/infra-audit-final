"""Firewall step for the replica, run by the operator. Adds exactly two allow rules on auditlab-collector-2.

  python -I open_replica_port.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import nodes  # noqa: E402

SOURCES = ("store", "collector-1")
ips = nodes.addresses()
print("auditlab-collector-2 ufw: 2 allow rules, nothing else")
for source in SOURCES:
    print(f"  allow tcp/9443 from auditlab-{source} ({nodes.mask(ips[source])})")
if input("type yes to add them: ").strip().lower() != "yes":
    raise SystemExit("cancelled, nothing changed")
for source in SOURCES:
    nodes.ssh("collector-2", "sudo", "ufw", "allow", "from", ips[source], "to", "any", "port", "9443", "proto", "tcp")
for source in SOURCES:
    reached = nodes.ssh(source, "curl", "-fsS", "--max-time", "5", "--cacert", "/etc/infra-audit/ca.pem",
                        f"https://{ips['collector-2']}:9443/health", check=False).returncode == 0
    print(f"auditlab-{source} -> replica:", "OK" if reached else "FAILED")
