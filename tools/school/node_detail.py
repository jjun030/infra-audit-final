"""Detailed status of one assignment VM, for the extra captures."""
import sys
from pathlib import Path

work = Path(__file__).resolve().parent
sys.path.insert(0, str(work))
import nodes  # noqa: E402

role = sys.argv[1]
ips = nodes.addresses()
for args in (("hostname",), ("nproc",), ("free", "-m"), ("df", "-h", "/"),
             ("systemctl", "status", "infra-audit", "--no-pager", "-n", "3"),
             ("ss", "-ltn"), ("sudo", "ufw", "status", "verbose")):
    result = nodes.ssh(role, *args, check=False)
    text = result.stdout.decode("utf-8", "replace")
    for name, ip in ips.items():
        text = text.replace(ip, f"<{name}>")
    print("$ " + " ".join(args))
    for line in text.splitlines():
        if line.strip():
            print("  " + line.rstrip()[:150])
