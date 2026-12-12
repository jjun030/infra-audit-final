"""The follow-up changes the owner asked for, each gated on its exact target.

  python -I tf_followup.py loadgen-create|loadgen-destroy|store-medium|store-small
"""
import datetime
import json
import os
import re
import subprocess
import sys
from pathlib import Path

work = Path(__file__).resolve().parent
sys.path.insert(0, str(work))
import cs_list  # noqa: E402
sys.path.insert(0, str(Path(__file__).resolve().parent))
from repo_root import ROOT as REPO_ROOT  # noqa: E402
import settings  # noqa: E402

root = REPO_ROOT
terraform = settings.tool("terraform", root)
LOADGEN = ("cloudstack_instance.loadgen", "auditlab-loadgen")
STORE = ('cloudstack_instance.node["store"]', "auditlab-store")
STAGES = {
    "loadgen-create": ("22", "loadgen", ["create"], LOADGEN, []),
    "loadgen-destroy": ("25", "loadgen", ["delete"], LOADGEN, ["-destroy"]),
    "store-medium": ("23", "school", ["update"], STORE, ["-var=store_offering=Medium"]),
    "store-small": ("24", "school", ["update"], STORE, ["-var=store_offering=Small"]),
}
stage = sys.argv[1]
number, folder, action, (address, name), extra = STAGES[stage]
module = root / "terraform" / folder
env = dict(os.environ, CHECKPOINT_DISABLE="1")
assign = lambda p: dict(re.findall(r'(?m)^\s*(\w+)\s*=\s*"([^"\r\n]*)"', p.read_text("utf-8-sig")))
secret, config = assign(work.parent / "secret.tfvars"), assign(work / "school.tfvars")
hidden = [secret["api_key"], secret["secret_key"], config["ssh_public_key"], config["shared_network_id"]]
log = []


def say(text):
    for value in hidden:
        text = text.replace(value, "****")
    text = re.sub(r"\b\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}\b", "x.x.x.x", text)
    text = f"{datetime.datetime.now(datetime.timezone.utc):%H:%M:%SZ} {text}"
    print(text, flush=True)
    log.append(text)


def finish(code):
    (root / "evidence" / "school" / f"{number}_{stage}.txt").write_text("\n".join(log) + "\n", encoding="utf-8")
    sys.exit(code)


def tf(*args):
    return subprocess.run([terraform, *args], cwd=module, env=env, capture_output=True, timeout=420)


def inventory():
    found = cs_list.call("listVirtualMachines", listall="true").get("virtualmachine", [])
    return {v["id"]: (v["name"], v["state"], v["created"], v["cpunumber"], v["memory"]) for v in found}


say(f"auditlab | {stage} | expected: {action[0]} 1 = {name}")
if not (module / ".terraform").exists():
    cache = dict(env, TF_PLUGIN_CACHE_DIR=str(root / ".work" / "plugin-cache"))
    done = subprocess.run([terraform, "init", "-input=false", "-no-color"], cwd=module, env=cache, capture_output=True)
    say(f"terraform init exit {done.returncode}")
    if done.returncode:
        finish(1)

plan_file = work / f"{stage}.tfplan"
var_files = [f"-var-file={work.parent / 'secret.tfvars'}", f"-var-file={work / 'school.tfvars'}"]
result = tf("plan", "-input=false", "-no-color", *var_files, *extra, f"-out={plan_file}")
for line in (result.stdout + result.stderr).decode("utf-8", "replace").splitlines():
    if re.search(r"^Plan:|^No changes|^Error|# \S+ will be", line):
        say(line.strip())
if result.returncode:
    finish(1)
subprocess.run(["icacls", str(plan_file), "/inheritance:r", "/grant:r", os.environ["USERNAME"] + ":(F)"], capture_output=True)
changes = [c for c in json.loads(tf("show", "-json", str(plan_file)).stdout).get("resource_changes", [])
           if c["mode"] == "managed" and c["change"]["actions"] != ["no-op"]]
if len(changes) != 1:
    say("STOP: not exactly one change")
    finish(3)
change = changes[0]
before_after = change["change"]["after"] or change["change"]["before"]
if change["address"] != address or change["change"]["actions"] != action or before_after["name"] != name:
    say("STOP: target differs")
    finish(3)
if action == ["update"]:
    old, new = change["change"]["before"], change["change"]["after"]
    differing = [k for k in new if k in old and old[k] != new[k]]
    if differing != ["service_offering"]:
        say(f"STOP: unexpected attribute change {differing}")
        finish(3)
    say("only attribute changed: service_offering")

before = inventory()
if action == ["create"] and name in {v[0] for v in before.values()}:
    say("STOP: name already exists")
    finish(3)
changed_id = None if action == ["create"] else change["change"]["before"]["id"]
if changed_id and before.get(changed_id, ("",))[0] != name:
    say("STOP: state and cloud differ")
    finish(3)
others = {i: v for i, v in before.items() if i != changed_id}
say(f"pre-check passed: target {name}; other VMs {len(others)}")
result = tf("apply", "-input=false", "-no-color", str(plan_file))
for line in (result.stdout + result.stderr).decode("utf-8", "replace").splitlines():
    if line.strip() and re.search(r"Creating|complete|Modifying|Modifications|Destroying|Error", line) and "Still" not in line:
        say(line.strip())
if (module / "terraform.tfstate").exists():
    subprocess.run(["icacls", str(module / "terraform.tfstate"), "/inheritance:r", "/grant:r",
                    os.environ["USERNAME"] + ":(F)"], capture_output=True)
after = inventory()
for vm in after.values():
    if vm[0] == name:
        say(f"cloud: {name} {vm[1]} cpu={vm[3]} memory={vm[4]}")
say(f"other VMs unchanged: {all(after.get(i) == v for i, v in others.items())} ({len(others)}); total {len(after)}; "
    f"cpu {sum(v[3] for v in after.values())}/16")
finish(result.returncode)
