"""Which paths are open and which are refused, measured with plain connection attempts. Changes nothing.

--narrow: expect the state after firewall_rules.py."""
import socket
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import nodes  # noqa: E402

PROBE = """import socket, sys
try:
    socket.create_connection((sys.argv[1], int(sys.argv[2])), 4).close()
    print('open')
except OSError as error:
    print('refused-or-dropped', type(error).__name__)"""
ips = nodes.addresses()
CASES = (("operator-pc", "collector-1", 8443, True), ("operator-pc", "store", 22, True),
         ("operator-pc", "store", 9443, "--narrow" not in sys.argv), ("operator-pc", "collector-2", 9443, False),
         ("store", "collector-2", 9443, True), ("collector-1", "collector-2", 9443, True),
         ("collector-1", "store", 9443, True), ("collector-2", "store", 9443, True),
         ("collector-1", "store", 22, False), ("collector-2", "collector-1", 22, False),
         ("collector-2", "collector-1", 8443, False), ("store", "collector-1", 8443, False),
         ("store", "collector-2", 8443, False), ("store", "collector-2", 22, False))
wrong = 0
for source, target, port, allowed in CASES:
    if source == "operator-pc":
        try:
            socket.create_connection((ips[target], port), 4).close()
            result = "open"
        except OSError as error:
            result = "refused-or-dropped " + type(error).__name__
    else:
        result = nodes.ssh(source, "python3", "-c", PROBE, ips[target], str(port)).stdout.decode().strip()
    match = (result == "open") == allowed
    wrong += not match
    print(f"{source:12} -> {target:12} tcp/{port:<5} expect {'open' if allowed else 'deny':4} got {result}"
          f"{'' if match else '  MISMATCH'}", flush=True)
print("paths", len(CASES), "mismatches", wrong)
raise SystemExit(int(bool(wrong)))
