"""Plan the VPC stack, check it, and hand the apply to the operator (it contains ACL and port-forwarding rules).

  python -I tf_vpc.py plan      # saved plan, targets, policy, masked detail in evidence
  python -I tf_vpc.py saved     # right before the operator's apply: the saved plan is the one reviewed (hash, targets)
  python -I tf_vpc.py verify    # after the operator's apply: state against the cloud, other VMs unchanged

The operator applies the saved file only: terraform -chdir=terraform/vpc apply "<work>/vpc.tfplan". A plain
"terraform apply" would make a new plan that nobody reviewed.
"""
import hashlib
import runpy
import tempfile
import json
import os
import re
import subprocess
import sys
from pathlib import Path

work = Path(__file__).resolve().parent
sys.path.insert(0, str(work))
import cs_list  # noqa: E402
import settings  # noqa: E402
sys.path.insert(0, str(Path(__file__).resolve().parent))
from repo_root import ROOT as REPO_ROOT  # noqa: E402

root = REPO_ROOT
module, evidence = root / "terraform" / "vpc", root / "evidence" / "school"
terraform = settings.tool("terraform", root)
plan_file, vars_file = work / "vpc.tfplan", work / "vpc.tfvars"
env = dict(os.environ, CHECKPOINT_DISABLE="1")
secret, values = settings.secret(), settings.vpc_vars()
if not (module / ".terraform").exists():
    raise SystemExit(f'run first: terraform -chdir="{module}" init')
hidden = [secret["api_key"], secret["secret_key"], values["ssh_public_key"], values["admin_cidr"].split("/")[0]]


def scrub(text):
    for value in hidden:
        text = text.replace(value, "****")
    text = re.sub(r"(?m)^(\s*[+~-]?\s*user_data\s*=).*$", r'\1 "****"', text)
    return re.sub(r"\b\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}\b", lambda m: m.group(0) if m.group(0).startswith("172.30.")
                  or m.group(0) == "0.0.0.0" else "x.x.x.x", text)


def tf(*args):
    return subprocess.run([terraform, *args], cwd=module, env=env, capture_output=True)


def inventory():
    return {v["id"]: (v["name"], v["state"]) for v in cs_list.call("listVirtualMachines", listall="true")["virtualmachine"]}


review_file = work / "vpc.review.json"
policy_file = root / "tools" / "plan-policy-vpc.py"


def reviewed_document(path):
    shown = tf("show", "-json", str(path))
    if shown.returncode:
        raise SystemExit("could not read the saved Terraform plan")
    return shown.stdout


def check_policy(document):
    small = next(o["id"] for o in cs_list.call("listServiceOfferings")["serviceoffering"] if o["name"] == "Small")
    # Use the same rule implementation and verdict as the standalone checker and fresh-folder check.
    policy = runpy.run_path(str(policy_file))
    code = policy["main"](document, small)
    if code != 0:
        raise SystemExit(code)


def plan():
    # A failed new review cannot reuse a previous successful receipt.
    review_file.unlink(missing_ok=True)
    with tempfile.TemporaryDirectory(dir=work) as staging:
        stage = Path(staging)
        candidate = stage / "candidate.tfplan"
        result = tf("plan", "-input=false", "-no-color", f"-var-file={work.parent / 'secret.tfvars'}",
                    f"-var-file={vars_file}", f"-out={candidate}")
        for line in scrub((result.stdout + result.stderr).decode("utf-8", "replace")).splitlines():
            if re.search(r"^Plan:|Error|# \S+ will be", line):
                print(line.strip(), flush=True)
        if result.returncode:
            raise SystemExit(2)
        subprocess.run(["icacls", str(candidate), "/inheritance:r", "/grant:r", os.environ["USERNAME"] + ":(F)"],
                       capture_output=True, check=True)
        document = reviewed_document(candidate)
        check_policy(document)
        plain = tf("show", "-no-color", str(candidate))
        if plain.returncode:
            raise SystemExit("could not render the plan for review")
        public = scrub(plain.stdout.decode("utf-8", "replace"))
        if any(value in public for value in hidden):
            raise SystemExit("plan masking failed")
        prefix = sys.argv[2] if len(sys.argv) > 2 else "82"
        (evidence / f"{prefix}_plan_vpc_detail.txt").write_text(public, encoding="utf-8")
        before = stage / "vpc-before.json"
        before.write_text(json.dumps(inventory()), encoding="utf-8")
        digest = hashlib.sha256(candidate.read_bytes()).hexdigest()
        receipt = stage / "review.json"
        receipt.write_text(json.dumps({"version": 1, "policy": "pass", "sha256": digest}), encoding="utf-8")
        before.replace(work / "vpc-before.json")
        candidate.replace(plan_file)
        receipt.replace(review_file)
        print("plan sha256", digest, "| NOT APPLIED", flush=True)


def saved():
    try:
        receipt = json.loads(review_file.read_text(encoding="utf-8"))
        digest = hashlib.sha256(plan_file.read_bytes()).hexdigest()
    except (OSError, ValueError):
        raise SystemExit("no valid policy review; run plan again")
    if receipt != {"version": 1, "policy": "pass", "sha256": digest}:
        raise SystemExit("review does not match this plan; run plan again")
    document = reviewed_document(plan_file)
    check_policy(document)
    for change in json.loads(document)["resource_changes"]:
        if change["change"]["actions"] != ["no-op"]:
            print("#", "/".join(change["change"]["actions"]), change["address"])
    if hashlib.sha256(plan_file.read_bytes()).hexdigest() != digest:
        raise SystemExit("saved file changed during review")
    print("saved plan sha256", digest, "| matches the reviewed plan; policy passed")


mode = sys.argv[1]
if mode == "plan":
    plan()
    raise SystemExit(0)
if mode == "saved":
    saved()
    raise SystemExit(0)

if mode == "verify":
    before = json.loads((work / "vpc-before.json").read_text())
    after = inventory()
    state = json.loads((module / "terraform.tfstate").read_text())
    mine = {i["attributes"]["id"]: i["attributes"]["name"] for r in state["resources"]
            if r["mode"] == "managed" and r["type"] == "cloudstack_instance" for i in r["instances"]}
    for vm_id, name in sorted(mine.items(), key=lambda kv: kv[1]):
        print(name, after.get(vm_id, ("missing", ""))[1], "in cloud" if vm_id in after else "NOT IN CLOUD")
    unchanged = all(after.get(i) == tuple(v) for i, v in before.items())
    print(f"VMs before {len(before)}, after {len(after)}, earlier VMs unchanged {unchanged}")
    print("resources in state", sum(len(r["instances"]) for r in state["resources"] if r["mode"] == "managed"))
    raise SystemExit(0 if unchanged and len(mine) == 5 and all(i in after for i in mine) else 1)
raise SystemExit(__doc__)
