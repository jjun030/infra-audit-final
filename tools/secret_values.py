"""The operator's real secret values, gathered from whatever private files exist, for exact-value checks.

Used by tools/school/package.py (text files in the ZIP) and tools/ocr-findings.py (OCR text of images and PDFs).
Values never leave this module except as bytes to search for; callers print labels, file names and counts only.

Added 2026-12-07. The earlier package.py assumed that when secret.tfvars exists, the old school.tfvars and both
Terraform states exist too, so it stopped on a PC that only has the final VPC files. Each source is now optional:

  full     every core source of the final VPC was read (API keys, vpc.tfvars, VPC tokens, SSH key, VPC state)
  partial  some values were read, but a core source is absent or unreadable (the missing ones are named)
  none     no private file was found (another PC, a container): only the pattern checks ran

The private folder is %LOCALAPPDATA%\\DKU-InfraAudit; AUDITLAB_PRIVATE_DIR overrides it and AUDITLAB_HOME the folder
holding .ssh (tests use fake values there).
"""
import json
import os
import re
from pathlib import Path

CORE = ("secret.tfvars", "work/vpc.tfvars", "work/pki-vpc/tokens.json", "ssh key", "terraform/vpc state")


# Match the three private address blocks in text and OCR. The published design
# intentionally uses the VPC 172.30/16 range in its diagrams and examples.
OCTET = r"(?:25[0-5]|2[0-4][0-9]|1[0-9]{2}|[1-9]?[0-9])"
PRIVATE_IPV4 = (
    rf"(?<![\d.])(?!172\.30\.)(?:10\.{OCTET}|192\.168|172\.(?:1[6-9]|2[0-9]|3[01]))"
    rf"\.{OCTET}\.{OCTET}(?![\d.])"
)


def private_dir():
    if os.environ.get("AUDITLAB_PRIVATE_DIR"):
        return Path(os.environ["AUDITLAB_PRIVATE_DIR"])
    return Path(os.environ.get("LOCALAPPDATA", "/nonexistent")) / "DKU-InfraAudit"


def _assign(path):
    return dict(re.findall(r'(?m)^\s*(\w+)\s*=\s*"([^"\r\n]*)"', path.read_text("utf-8-sig")))


def _tfvars(values, path, tag):
    found = _assign(path)
    if found.get("ssh_public_key", "").count(" ") >= 1:
        values[f"ssh public body ({tag})"] = found["ssh_public_key"].split()[1]
    if found.get("admin_cidr"):
        values[f"vpn egress ({tag})"] = found["admin_cidr"].split("/")[0]
    if tag == "vpc" and not (values.get("vpn egress (vpc)") and values.get("ssh public body (vpc)")):
        return False
    if found.get("shared_network_id"):
        values[f"network id ({tag})"] = found["shared_network_id"]


def _state(values, path, stack):
    state = json.loads(path.read_text("utf-8-sig"))
    addresses = 0
    for resource in state.get("resources", []):
        if resource.get("mode") == "managed" and resource.get("type") in ("cloudstack_instance", "cloudstack_ipaddress"):
            for item in resource.get("instances", []):
                address = item.get("attributes", {}).get("ip_address")
                # VPC addresses inside 172.30.0.0/16 are the documented design range, not reachable from outside.
                if address and not address.startswith("172.30."):
                    addresses += 1
                    values[f"ip {stack} {resource.get('name')} {item.get('index_key')}"] = address
    return addresses > 0


def collect(root, base=None, home=None):
    """(values {label: value}, sources [{name, status, values}], mode). status: read / absent / unreadable."""
    base, home = base or private_dir(), Path(home or os.environ.get("AUDITLAB_HOME") or Path.home())
    values, sources = {}, []

    def source(name, path, reader):
        if not path.exists():
            sources.append(dict(name=name, status="absent", values=0))
            return
        before = len(values)
        try:
            complete = reader(path)
        except (OSError, ValueError, KeyError, IndexError, TypeError, AttributeError):
            sources.append(dict(name=name, status="unreadable", values=0))
            return
        status = "incomplete" if complete is False or len(values) == before else "read"
        sources.append(dict(name=name, status=status, values=len(values) - before))

    def secret(path):
        found = _assign(path)
        for key in ("api_key", "secret_key"):
            if found.get(key):
                values[key] = found[key]
        return bool(found.get("api_key") and found.get("secret_key"))

    def tokens(tag):
        def read(path):
            saved = json.loads(path.read_text("utf-8-sig"))
            for name, value in saved.items():
                if isinstance(value, str) and len(value) >= 16:
                    values[f"token {tag}/{name}"] = value
            expected = ("read", "write", "upstream_read", "upstream_write", "replication", "backup")
            return tag != "pki-vpc" or all(f"token {tag}/{role}" in values for role in expected)
        return read

    def private_key(path):
        lines = [line.strip() for line in path.read_text().splitlines() if line.strip()]
        if len(lines) < 3 or not re.fullmatch(r"-----BEGIN (?:[A-Z0-9 ]+ )?PRIVATE KEY-----", lines[0]):
            return False
        if lines[-1] != lines[0].replace("BEGIN", "END", 1):
            return False
        label = "private " + path.parent.name + "/" + path.name
        for i, fragment in enumerate(lines[1:-1]):
            if len(fragment) >= 16:
                values[label if i == 0 else f"{label} line {i+1}"] = fragment
        return label in values

    source("secret.tfvars", base / "secret.tfvars", secret)
    source("work/vpc.tfvars", base / "work" / "vpc.tfvars", lambda p: _tfvars(values, p, "vpc"))
    source("work/school.tfvars", base / "work" / "school.tfvars", lambda p: _tfvars(values, p, "school"))
    source("work/pki-vpc/tokens.json", base / "work" / "pki-vpc" / "tokens.json", tokens("pki-vpc"))
    source("work/pki/tokens.json", base / "work" / "pki" / "tokens.json", tokens("pki"))
    source("ssh key", home / ".ssh" / "auditlab_ed25519", private_key)
    for folder in ("pki", "pki-vpc"):
        for key in sorted((base / "work" / folder).glob("*.key")):
            source(f"work/{folder}/{key.name}", key, private_key)
    source("terraform/vpc state", Path(root) / "terraform" / "vpc" / "terraform.tfstate", lambda p: _state(values, p, "vpc"))
    source("terraform/school state", Path(root) / "terraform" / "school" / "terraform.tfstate",
           lambda p: _state(values, p, "school"))
    status = {s["name"]: s["status"] for s in sources}
    core_complete = all(status.get(name) == "read" for name in CORE)
    found_keys_read = all(s["status"] == "read" for s in sources if s["name"].endswith(".key"))
    mode = "none"
    if values:
        mode = "full" if core_complete and found_keys_read else "partial"
    return values, sources, mode


def describe(sources, mode):
    """One line for the console: the mode and which sources were missing, never a value."""
    missing = [s["name"] + (" (unreadable)" if s["status"] == "unreadable" else "") for s in sources
               if s["status"] != "read" and (s["name"] in CORE or s["status"] in ("unreadable", "incomplete"))]
    read = sum(s["status"] == "read" for s in sources)
    if mode == "none":
        return "none (no usable private values: pattern checks only)"
    return f"{mode} ({read} of {len(sources)} sources read" + (f"; missing: {', '.join(missing)})" if missing else ")")


def present(values, data):
    """Labels whose value occurs in data (bytes or str); for str also with whitespace removed (OCR splits lines)."""
    if isinstance(data, bytes):
        return sorted(label for label, value in values.items() if value and value.encode() in data)
    flat = re.sub(r"\s+", "", data)
    return sorted(label for label, value in values.items() if value and (value in data or value in flat))
