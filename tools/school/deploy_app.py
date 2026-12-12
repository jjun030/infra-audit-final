"""Replace service.py on the three auditlab VMs and restart its services. Configs and firewalls stay as they are."""
import hashlib
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import nodes  # noqa: E402

data = (nodes.ROOT / "app" / "service.py").read_bytes().replace(b"\r\n", b"\n")
ips = nodes.addresses()
want = hashlib.sha256(data).hexdigest()
print("service.py sha256", want[:16], flush=True)
for role, units in (("store", ("infra-audit",)), ("collector-2", ("infra-audit-store", "infra-audit")),
                    ("collector-1", ("infra-audit",))):
    nodes.ssh(role, "sudo", "install", "-m", "0644", "-o", "root", "-g", "root", "/dev/stdin",
              "/opt/infra-audit/service.py", data=data)
    have = nodes.ssh(role, "sha256sum", "/opt/infra-audit/service.py").stdout.decode().split()[0]
    if have != want:
        raise SystemExit(f"{role}: copy differs")
    for unit in units:
        nodes.ssh(role, "sudo", "systemctl", "restart", unit)
        port = 9443 if role == "store" or unit.endswith("-store") else 8443
        for _ in range(40):
            if nodes.ssh(role, "curl", "-fsS", "--max-time", "3", "--cacert", "/etc/infra-audit/ca.pem",
                         f"https://{ips[role]}:{port}/health", check=False).returncode == 0:
                print(f"auditlab-{role} {unit}: same hash, healthy", flush=True)
                break
            time.sleep(1)
        else:
            raise SystemExit(f"{role} {unit}: not healthy")
