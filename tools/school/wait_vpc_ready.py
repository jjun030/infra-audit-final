"""Wait until the five VPC VMs answer SSH and cloud-init has finished.

cloud-init's package refresh hangs in this VPC (no route to the mirror). The packages it needs are in the template, so a
refresh still running after 90 s is stopped; the rest of cloud-init (users, keys, ufw) then completes as usual.
"""
import socket
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import nodes  # noqa: E402

began = time.monotonic()
roles = list(nodes.addresses())
for role in roles:
    host, port = nodes.endpoint(role)
    while True:
        try:
            socket.create_connection((host, port), 5).close()
            break
        except OSError:
            if time.monotonic() - began > 900:
                raise SystemExit(f"{role}: SSH did not open")
            time.sleep(5)
print(f"SSH open on all five after {time.monotonic() - began:.0f} s", flush=True)
stopped = set()
while True:
    states = {}
    for role in roles:
        out = nodes.ssh(role, "sh", "-c", "cloud-init status | cut -d' ' -f2; ps -eo etimes,args | "
                        "awk '/apt-get.*update/ && !/awk/ {print $1}' | head -1", check=False, timeout=60, first=True)
        lines = out.stdout.decode().split()
        states[role] = lines[0] if lines else "unknown"
        if len(lines) > 1 and int(lines[1]) > 90 and role not in stopped:
            nodes.ssh(role, "sudo", "pkill", "-f", "apt-get.*update", check=False)
            stopped.add(role)
    print(time.strftime("%H:%M:%S"), states, flush=True)
    if all(s in ("done", "error") for s in states.values()):
        break
    if time.monotonic() - began > 1800:
        raise SystemExit("cloud-init did not finish")
    time.sleep(20)
for role in roles:
    ufw = nodes.ssh(role, "sudo", "ufw", "status").stdout.decode().splitlines()[0]
    print(f"auditlab-vpc-{role}: cloud-init {states[role]}, {ufw}, package refresh stopped: {role in stopped}", flush=True)
print(f"ready after {time.monotonic() - began:.0f} s")
