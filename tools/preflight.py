"""Windows loopback preflight. Report presence and connectivity separately."""
import datetime
import json
import os
import shutil
import socket
import subprocess
from pathlib import Path

result = {"started_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
          "tools": {name: bool(shutil.which(name)) for name in ("terraform", "ssh", "tflint", "trivy", "checkov")},
          "cloudstack_env_pair_present": all(os.environ.get("TF_VAR_" + name) for name in ("api_key", "secret_key")),
          "ssh_verification": "requires an approved new guest and operator credential"}
routes = subprocess.run(["ipconfig"], capture_output=True)
result["openvpn_adapter_hint"] = any(name in routes.stdout.lower() for name in (b"openvpn", b"wintun", b"tap-windows"))
result["openvpn_connected"] = "unverified"
try:
    with socket.create_connection(("dku.kloud.zone", 443), timeout=3):
        result["school_api_tcp_443"] = True
except OSError:
    result["school_api_tcp_443"] = False
result["ended_utc"] = datetime.datetime.now(datetime.timezone.utc).isoformat()
Path("evidence/local/preflight.json").write_text(json.dumps(result, indent=2))
print(f'EVIDENCE school_api_tcp_443={int(result["school_api_tcp_443"])}')
for name, exists in result["tools"].items():
    print(f"EVIDENCE tool_{name}={int(exists)}")

