"""Inputs of the work folder, with messages that say exactly what to create when something is missing.

Layout (all outside the repository):
  <work>\\..\\secret.tfvars   api_key, secret_key            (never in the repository)
  <work>\\vpc.tfvars          admin_cidr, ssh_public_key, prefix (copy of terraform/vpc/terraform.tfvars.example)
  <work>\\pki-vpc\\           private CA, tokens, leaf keys   (created by deploy_vpc.py)
"""
import re
import shutil
import sys
from pathlib import Path

WORK = Path(__file__).resolve().parent
SECRET = WORK.parent / "secret.tfvars"
VPC_VARS = WORK / "vpc.tfvars"


def assign(path):
    return dict(re.findall(r'(?m)^\s*(\w+)\s*=\s*"([^"\r\n]*)"', path.read_text("utf-8-sig")))


def secret():
    if not SECRET.exists():
        raise SystemExit(f"missing {SECRET}: create it with two lines, api_key = \"...\" and secret_key = \"...\" "
                         "(CloudStack console > account > API keys). It must stay outside the repository.")
    values = assign(SECRET)
    for key in ("api_key", "secret_key"):
        if not values.get(key):
            raise SystemExit(f"{SECRET} has no {key}")
    return values


def vpc_vars():
    """The VPC variables. An older work folder only had school.tfvars: the two shared values are taken from it."""
    if not VPC_VARS.exists():
        school = WORK / "school.tfvars"
        if school.exists():
            old = assign(school)
            VPC_VARS.write_text(f'admin_cidr     = "{old["admin_cidr"]}"\nssh_public_key = "{old["ssh_public_key"]}"\n'
                                'prefix         = "auditlab-vpc"\n', encoding="utf-8")
        else:
            raise SystemExit(f"missing {VPC_VARS}: copy terraform/vpc/terraform.tfvars.example there and set "
                             "admin_cidr (the VPN exit address the VMs see, /32) and ssh_public_key "
                             "(the .pub line of a dedicated Ed25519 key).")
    values = assign(VPC_VARS)
    for key in ("admin_cidr", "ssh_public_key"):
        if not values.get(key) or "replace-with" in values[key]:
            raise SystemExit(f"{VPC_VARS}: set {key}")
    return values


def openssl():
    for candidate in (shutil.which("openssl"), r"C:\Program Files\Git\ucrt64\bin\openssl.exe",
                      r"C:\Program Files\Git\usr\bin\openssl.exe"):
        if candidate and Path(candidate).exists():
            return candidate
    raise SystemExit("openssl not found: install Git for Windows or put openssl on PATH")


def tool(name, root=None):
    """terraform or tflint: the copy under <repo>/.work if the operator keeps one there, otherwise the one on PATH."""
    if root is not None:
        local = Path(root) / ".work" / name / f"{name}.exe"
        if local.exists():
            return str(local)
    found = shutil.which(name)
    if found:
        return found
    raise SystemExit(f"{name} not found: install it and put it on PATH (Terraform 1.9.x, TFLint 0.55.x), "
                     f"or place it at <repo>\\.work\\{name}\\{name}.exe")


if __name__ == "__main__":
    secret()
    print("secret.tfvars: present (values not shown)")
    print("vpc.tfvars:", {k: ("set" if v else "empty") for k, v in vpc_vars().items()})
    print("openssl:", openssl())
    print("terraform:", tool("terraform"))
    print("tflint:", tool("tflint"))
    sys.exit(0)
