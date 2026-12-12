"""SSH access to the approved assignment VMs, resolved only from Terraform state.

The VPC stack is used once its state holds VMs; AUDITLAB_STACK=school selects the shared-network stack.
"""
import json
import os
import re
import shlex
import subprocess
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from repo_root import ROOT as REPO_ROOT  # noqa: E402

ROOT = REPO_ROOT
WORK = Path(__file__).resolve().parent
KEY = Path.home() / ".ssh" / "auditlab_ed25519"
APPROVED = ("store", "collector-1", "collector-2")
VPC_ROLES = {"collector-1": ("app", 2201), "collector-2": ("app", 2202), "store": ("data", 2203),
             "replica": ("data", 2204), "backup": ("data", 2205)}


def _state(name):
    path = ROOT / "terraform" / name / "terraform.tfstate"
    return json.loads(path.read_text()) if path.exists() else {"resources": []}


def stack():
    if os.environ.get("AUDITLAB_STACK") in ("school", "vpc"):
        return os.environ["AUDITLAB_STACK"]
    return "vpc" if any(r["type"] == "cloudstack_instance" and r["instances"] for r in _state("vpc")["resources"]) else "school"


KNOWN_HOSTS = WORK / ("known_hosts.vpc" if stack() == "vpc" else "known_hosts")


def addresses():
    out = {}
    if stack() == "vpc":
        for resource in _state("vpc")["resources"]:
            if resource["mode"] == "managed" and resource["type"] == "cloudstack_instance":
                for item in resource["instances"]:
                    if item["index_key"] in VPC_ROLES and item["attributes"]["name"] == f"auditlab-vpc-{item['index_key']}":
                        out[item["index_key"]] = item["attributes"]["ip_address"]
        assert set(out) == set(VPC_ROLES), "VPC state is incomplete"
        return out
    for resource in _state("school")["resources"]:
        if resource["mode"] == "managed" and resource["type"] == "cloudstack_instance":
            for item in resource["instances"]:
                role, attrs = item["index_key"], item["attributes"]
                if role in APPROVED and attrs["name"] == f"auditlab-{role}":
                    out[role] = attrs["ip_address"]
    assert "store" in out and "collector-1" in out
    return out


def endpoint(role):
    """(host, port) for SSH: the private address on the shared network, the tier's public address in the VPC."""
    if stack() != "vpc":
        return addresses()[role], 22
    public = {i["index_key"]: i["attributes"]["ip_address"] for r in _state("vpc")["resources"]
              if r["mode"] == "managed" and r["type"] == "cloudstack_ipaddress" for i in r["instances"]}
    tier, port = VPC_ROLES[role]
    return public[tier], port


def public_addresses():
    return {i["index_key"]: i["attributes"]["ip_address"] for r in _state("vpc")["resources"]
            if r["mode"] == "managed" and r["type"] == "cloudstack_ipaddress" for i in r["instances"]}


def mask(text):
    return re.sub(r"\b(\d{1,3}\.\d{1,3})\.\d{1,3}\.\d{1,3}\b", r"\1.x.x", text)


def ssh(role, *args, check=True, data=None, timeout=120, first=False):
    host, port = endpoint(role)
    # accept-new pins the key on the first contact with a VM we just created, then refuses changes.
    command = ["ssh", "-i", str(KEY), "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes",
               "-o", "ConnectTimeout=10", "-o", f"StrictHostKeyChecking={'accept-new' if first else 'yes'}",
               "-o", f"UserKnownHostsFile={KNOWN_HOSTS}", "-p", str(port), f"ubuntu@{host}", shlex.join(args)]
    result = subprocess.run(command, input=data if data is not None else b"", capture_output=True, timeout=timeout)
    if check and result.returncode:
        raise RuntimeError(f"{role}: exit {result.returncode}: " + mask(result.stderr.decode("utf-8", "replace"))[-800:])
    return result


if __name__ == "__main__":
    import socket
    import time

    for node in addresses():
        ip, port = endpoint(node)
        print("##", node, mask(ip), "port", port)
        deadline, is_open = time.monotonic() + 90, False
        while time.monotonic() < deadline and not is_open:
            try:
                socket.create_connection((ip, port), 5).close()
                is_open = True
            except OSError as error:
                last = type(error).__name__
                time.sleep(3)
        print("tcp ssh", is_open, "" if is_open else last)
        if not is_open:
            continue
        try:
            for step in (("cloud-init", "status", "--wait", "--long"), ("id", "-un"),
                         ("sudo", "ufw", "status", "verbose"),
                         ("sh", "-c", "echo ssh_client=${SSH_CLIENT%% *}; date -u +%s; python3 --version; nproc")):
                result = ssh(node, *step, check=False, timeout=300, first=True)
                print("$", " ".join(step), "-> exit", result.returncode)
                print(mask((result.stdout + result.stderr).decode("utf-8", "replace")).strip())
            print("local_epoch", int(time.time()))
        except subprocess.TimeoutExpired:
            print("ssh timeout")
