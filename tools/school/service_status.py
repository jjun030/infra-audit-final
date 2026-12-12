"""systemctl, firewall and TLS health, executed over SSH on each assignment VM."""
import sys
from pathlib import Path

work = Path(__file__).resolve().parent
sys.path.insert(0, str(work))
import nodes  # noqa: E402

ips = nodes.addresses()
for role in sorted(ips, reverse=True):
    print(f"[auditlab-{role}]")
    port = 9443 if role == "store" else 8443
    for shown, args in (
        ("systemctl is-active infra-audit", ("systemctl", "is-active", "infra-audit")),
        ("systemctl show infra-audit", ("systemctl", "show", "infra-audit", "-p",
                                         "SubState,ExecMainStartTimestamp,DynamicUser")),
        ("ufw status", ("sudo", "ufw", "status")),
        (f"curl --cacert ca.pem https://<{role}>:{port}/health",
         ("curl", "-sS", "--max-time", "5", "--cacert", "/etc/infra-audit/ca.pem",
          f"https://{ips[role]}:{port}/health")),
    ):
        result = nodes.ssh(role, *args, check=False)
        text = (result.stdout + result.stderr).decode("utf-8", "replace")
        for name, ip in ips.items():
            text = text.replace(ip, f"<{name}>")
        print(f"$ {shown}")
        for line in text.splitlines():
            if line.strip() and not line.startswith(("--", "To ", "Status")):
                print("  " + " ".join(line.split()))
