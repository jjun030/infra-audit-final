"""Plan and apply the three owner-approved stages. Anything else is refused.

  python -I tf_stage.py plan  c2|destroy|recreate|final-destroy|final-recreate
  python -I tf_stage.py apply c2|destroy|recreate|final-destroy|final-recreate

final-destroy deletes permanently: run apply only after the owner confirmed these three names.
apply uses the saved plan, re-checks its hash and targets, and proves the other VMs are unchanged.
"""
import datetime
import hashlib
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

ALL = ("store", "collector-1", "collector-2")
STAGES = {  # number in evidence, expected collector_count, action, roles
    "c2": ("08", 2, "create", ("collector-2",)),
    "destroy": ("11", 2, "delete", ALL),
    "recreate": ("12", 2, "create", ALL),
    "final-destroy": ("80", 2, "delete", ALL),
    "final-recreate": ("81", 2, "create", ALL),
}
mode, stage = sys.argv[1], sys.argv[2]
if mode not in ("plan", "apply") or stage not in STAGES:
    raise SystemExit(__doc__)
number, count, action, roles = STAGES[stage]
expected = {f'cloudstack_instance.node["{r}"]': f"auditlab-{r}" for r in roles}

root = REPO_ROOT
module, evidence = root / "terraform" / "school", root / "evidence" / "school"
terraform = settings.tool("terraform", root)
plan_file, vars_file = work / f"{stage}.tfplan", work / "school.tfvars"
hash_file = work / f"{stage}.tfplan.sha256"
done = work / f"{mode}_{stage}.done"
env = dict(os.environ, CHECKPOINT_DISABLE="1")
assign = lambda p: dict(re.findall(r'(?m)^\s*(\w+)\s*=\s*"([^"\r\n]*)"', p.read_text("utf-8-sig")))
secret, config = assign(work.parent / "secret.tfvars"), assign(vars_file)
hidden = [secret["api_key"], secret["secret_key"], config["ssh_public_key"],
          config["admin_cidr"].split("/")[0], config["shared_network_id"]]
log = []


def scrub(text):
    for value in hidden:
        text = text.replace(value, "****")
    text = re.sub(r"(?m)^(\s*(?:[+~-]|-/\+)?\s*user_data\s*=).*$", r'\1 "****"', text)
    return re.sub(r"\b\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}\b", "x.x.x.x", text)


def say(text):
    text = f"{datetime.datetime.now(datetime.timezone.utc):%H:%M:%SZ} {scrub(text)}"
    print(text, flush=True)
    log.append(text)


def finish(code):
    (evidence / f"{number}_{mode}_{stage}.txt").write_text("\n".join(log) + "\n", encoding="utf-8")
    done.write_text(str(code))
    sys.exit(code)


def tf(*args):
    return subprocess.run([terraform, *args], cwd=module, env=env, capture_output=True)


def inventory():
    found = cs_list.call("listVirtualMachines", listall="true").get("virtualmachine", [])
    return {v["id"]: (v["name"], v["state"], v["created"]) for v in found}


def check_targets(document):
    changes = [c for c in document.get("resource_changes", [])
               if c["mode"] == "managed" and c["change"]["actions"] != ["no-op"]]
    actual = {c["address"]: (c["change"]["after"] or c["change"]["before"])["name"] for c in changes}
    if actual != expected or any(c["change"]["actions"] != [action] for c in changes):
        say(f"STOP: plan targets differ from approval: {sorted(actual)}")
        finish(3)
    for address, name in sorted(expected.items()):
        say(f"target {action}: {name} ({address})")
    return changes


say(f"auditlab | terraform {mode} {stage} | approved: {action} {len(expected)}, change 0")
if not re.search(rf"(?m)^collector_count\s*=\s*{count}\s*$", vars_file.read_text("utf-8")):
    say(f"STOP: school.tfvars does not set collector_count = {count}")
    finish(3)

if mode == "plan":
    say(f"school.tfvars: collector_count = {count}")
    extra = ["-destroy"] if action == "delete" else []
    result = tf("plan", "-input=false", "-no-color", *extra, f"-var-file={work.parent / 'secret.tfvars'}",
                f"-var-file={vars_file}", f"-out={plan_file}")
    output = scrub((result.stdout + result.stderr).decode("utf-8", "replace"))
    for line in output.splitlines():
        if re.search(r"^Plan:|^No changes|Error|# \S+ will be", line):
            say(line.strip())
    if result.returncode:
        finish(1)
    subprocess.run(["icacls", str(plan_file), "/inheritance:r", "/grant:r", os.environ["USERNAME"] + ":(F)"],
                   capture_output=True)
    raw = tf("show", "-json", str(plan_file)).stdout
    check_targets(json.loads(raw))
    if action == "create":
        policy = subprocess.run([sys.executable, "-I", str(root / "tools" / "plan-policy.py"),
                                 config["shared_network_id"]], input=raw, capture_output=True)
        for line in policy.stdout.decode().splitlines():
            say(line)
        if policy.returncode:
            say("STOP: policy failed")
            finish(3)
    else:
        say("plan-policy forbids deletes by design; gated by exact-target check and owner approval")
    digest = hashlib.sha256(plan_file.read_bytes()).hexdigest()
    hash_file.write_text(digest)
    public = scrub(tf("show", "-no-color", str(plan_file)).stdout.decode("utf-8", "replace"))
    if any(value in public for value in hidden):
        say("STOP: masking incomplete")
        finish(2)
    (evidence / f"{number}_plan_{stage}_detail.txt").write_text(public, encoding="utf-8")
    say(f"plan sha256 {digest}")
    say("NOT APPLIED")
    finish(0)

if hashlib.sha256(plan_file.read_bytes()).hexdigest() != hash_file.read_text():
    say("STOP: plan hash differs")
    finish(3)
changes = check_targets(json.loads(tf("show", "-json", str(plan_file)).stdout))
before = inventory()
doomed = {c["change"]["before"]["id"] for c in changes} if action == "delete" else set()
for change in changes:
    if action == "delete":
        vm = before.get(change["change"]["before"]["id"])
        if not vm or vm[0] != expected[change["address"]]:
            say("STOP: state id and cloud name differ")
            finish(3)
    elif expected[change["address"]] in {v[0] for v in before.values()}:
        say("STOP: name already exists")
        finish(3)
others = {i: v for i, v in before.items() if i not in doomed}
say(f"pre-check passed; other VMs {len(others)}")
say(f"> terraform apply {stage}.tfplan")
proc = subprocess.Popen([terraform, "apply", "-input=false", "-no-color", str(plan_file)], cwd=module,
                        env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
for raw_line in proc.stdout:
    line = raw_line.decode("utf-8", "replace").rstrip()
    if line.strip() and "Still " not in line and not line.startswith(("Outputs:", "node_addresses")):
        say(line)
code = proc.wait()
say(f"apply exit: {code}")
after = inventory()
names = [v[0] for v in after.values()]
for name in sorted(expected.values()):
    say(f"cloud: {name} count={names.count(name)}")
say(f"other VMs unchanged: {all(after.get(i) == v for i, v in others.items())} ({len(others)}); "
    f"total {len(before)} -> {len(after)}")
finish(code)
