"""Set the interface MTU of the VPC VMs to the measured path MTU (1450), now and after reboots.

Without it, small requests work but large replication pages stall (1500-byte frames are dropped in the VPC path).
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import nodes  # noqa: E402

MTU = 1450
DROPIN = f"network:\n  version: 2\n  ethernets:\n    ens3:\n      mtu: {MTU}\n"


def apply():
    for role in nodes.addresses():
        nodes.ssh(role, "sudo", "install", "-m", "0600", "-o", "root", "-g", "root", "/dev/stdin",
                  "/etc/netplan/60-mtu.yaml", data=DROPIN.encode())
        nodes.ssh(role, "sudo", "netplan", "generate")  # validates the file; takes effect at boot
        nodes.ssh(role, "sudo", "ip", "link", "set", "dev", "ens3", "mtu", str(MTU))  # takes effect now
        now = nodes.ssh(role, "cat", "/sys/class/net/ens3/mtu").stdout.decode().strip()
        print(f"auditlab-vpc-{role}: mtu {now}", flush=True)


if __name__ == "__main__":
    apply()
