"""Follow README's VPC steps in a NEW folder: no .work, no .terraform, no provider cache, an empty work folder.

  python -I -X utf8 tools/fresh-folder-check.py OUT.txt [--zip SUBMISSION.zip] [--plan] [--inject-error]
  python -I -X utf8 tools/fresh-folder-check.py OUT.txt --offline-policy

- The repository comes from the submission ZIP (or a copy of this checkout without .work/.terraform/state).
- terraform and tflint are taken from PATH, as README assumes. `terraform init` downloads the pinned provider.
- --plan also runs tools/school/tf_vpc.py plan with the operator's own secret.tfvars and vpc.tfvars, copied into the
  temporary work folder and deleted with it. The plan only reads the cloud; nothing is applied.
- --inject-error adds a broken .tf file, to prove that the check then fails.
- --offline-policy runs only the policy steps on synthetic plans (no terraform, no cloud): a compliant plan must be
  read as pass, an open-ingress plan as violation, and an unreadable plan as checker_error.
Every step is checked; any unexpected exit code makes this command exit 1.

Policy steps (2026-12-07). The plan step used to look for `policy_fixture_open_ingress_refused=1`, a line the current
tools/plan-policy-vpc.py no longer prints, so a compliant plan was reported as FAILED. Policy steps are now judged by
plan-policy-vpc.verdict(), the same function the checker uses for its own last line.
"""
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
args = sys.argv[1:]
out = Path(args[0])
zip_path = Path(args[args.index("--zip") + 1]) if "--zip" in args else None
lines, failures = [], []
spec = importlib.util.spec_from_file_location("plan_policy_vpc", ROOT / "tools" / "plan-policy-vpc.py")
policy = importlib.util.module_from_spec(spec)
spec.loader.exec_module(policy)


def find(name):
    local = ROOT / ".work" / name / f"{name}.exe"
    return str(local) if local.exists() else shutil.which(name)


def step(title, command, cwd, env, expect=0, must_show=None, verdict=None, stdin=None):
    command = [str(c) for c in command]
    # Windows resolves a bare program name with this process's PATH, so resolve it with the child's PATH as README would.
    command[0] = shutil.which(command[0], path=env["PATH"]) or command[0]
    run = subprocess.run(command, cwd=cwd, capture_output=True, text=True, encoding="utf-8",
                         errors="replace", timeout=900, env=env, input=stdin)
    text = [l for l in (run.stdout + run.stderr).splitlines() if l.strip()]
    if verdict:  # a policy step: judged by the checker's own verdict(), not by one line of text
        got = policy.verdict(run.returncode, "\n".join(text))
        ok = got == verdict
        lines.append(f"[{'ok' if ok else 'FAILED'}] {title} -> exit {run.returncode}, verdict {got} (expected {verdict})")
    else:
        ok = run.returncode == expect and (must_show is None or any(must_show in l for l in text))
        lines.append(f"[{'ok' if ok else 'FAILED'}] {title} -> exit {run.returncode} (expected {expect}"
                     f"{', must show: ' + must_show if must_show else ''})")
    key = [l for l in text if any(k in l for k in ("Installing", "Installed", "Plan:", "policy_", "verdict", "Error"))]
    shown = key + [l for l in text[-4:] if l not in key]
    lines.extend("    " + l for l in shown)
    print("\n".join(lines[-1 - len(shown):]), flush=True)
    if not ok:
        failures.append(title)


def offline_policy():
    """The policy steps on synthetic plans: what README's plan step must read as pass, violation, checker_error."""
    good = policy.compliant()
    bad = policy.compliant()
    bad["resource_changes"][2]["change"]["after"]["rule"][0]["cidr_list"] = ["0.0.0.0/0"]
    samples = (("compliant plan", json.dumps(good), "pass"), ("open SSH ingress", json.dumps(bad), "violation"),
               ("plan cut off (unreadable)", json.dumps(good)[:40], "checker_error"),
               ("plan without resource fields", json.dumps({"resource_changes": [{"type": "x"}]}), "checker_error"))
    command = [sys.executable, "-I", "-X", "utf8", ROOT / "tools" / "plan-policy-vpc.py", "small"]
    for title, plan, expected in samples:
        step(f"offline policy: {title}", command, ROOT, dict(os.environ), verdict=expected, stdin=plan)


if "--offline-policy" in args:
    offline_policy()
    lines.append(f"failed steps: {failures or 'none'}; synthetic plans only, no terraform, nothing planned or applied")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(lines[-1])
    sys.exit(1 if failures else 0)

with tempfile.TemporaryDirectory(prefix="auditlab 새 폴더 ") as top:  # spaces and Korean on purpose
    top = Path(top)
    repo = top / "repo"
    if zip_path:
        with zipfile.ZipFile(zip_path) as z:
            z.extractall(top / "unzipped")
        repo = next((top / "unzipped").iterdir())
        lines.append(f"source: {zip_path.name}")
    else:
        shutil.copytree(ROOT, repo, ignore=shutil.ignore_patterns(".work", ".terraform", "*.tfstate*", "*.tfplan", "*.zip"))
        lines.append("source: copy of this checkout")
    leftovers = [p for p in (repo / ".work", repo / "terraform" / "vpc" / ".terraform") if p.exists()]
    lines.append(f"new folder has .work or .terraform: {bool(leftovers)}")
    if leftovers:
        failures.append("folder not clean")

    tool_dirs = {str(Path(find(n)).parent) for n in ("terraform", "tflint") if find(n)}
    env = {k: v for k, v in os.environ.items() if not k.startswith(("TF_PLUGIN_CACHE", "TF_CLI_CONFIG"))}
    env.update(CHECKPOINT_DISABLE="1", PATH=os.pathsep.join([*sorted(tool_dirs), env.get("PATH", "")]))
    env.pop("AUDITLAB_ROOT", None)
    lines.append("terraform and tflint come from PATH; no provider cache or plugin directory is configured")

    base = top / "DKU-InfraAudit"
    work = base / "work"
    # README 1: work folder
    shutil.copytree(repo / "tools" / "school", work)
    (work / "repo-root.txt").write_text(str(repo), encoding="utf-8")
    py = [sys.executable, "-I", "-X", "utf8"]
    step("README 1: missing inputs are named", [*py, work / "settings.py"], repo, env, expect=1, must_show="missing")
    if "--plan" in args:
        operator = Path(os.environ["LOCALAPPDATA"]) / "DKU-InfraAudit"
        shutil.copyfile(operator / "secret.tfvars", base / "secret.tfvars")
        shutil.copyfile(operator / "work" / "vpc.tfvars", work / "vpc.tfvars")
        shutil.copyfile(operator / "work" / "known_hosts.vpc", work / "known_hosts.vpc") if (operator / "work" / "known_hosts.vpc").exists() else None
        lines.append("inputs: the operator's secret.tfvars and vpc.tfvars, copied into the temporary work folder")
    else:
        (base / "secret.tfvars").write_text('api_key = "test-not-a-key"\nsecret_key = "test-not-a-key"\n', encoding="utf-8")
        subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "throwaway", "-f", str(top / "test_key")], check=True)
        example = (repo / "terraform" / "vpc" / "terraform.tfvars.example").read_text("utf-8")
        (work / "vpc.tfvars").write_text(example.replace("replace-with-operator-public-key",
                                                         (top / "test_key.pub").read_text().strip()), encoding="utf-8")
        lines.append("inputs: throwaway test values")
    step("README 1: inputs present, tools found on PATH", [*py, work / "settings.py"], repo, env, must_show="terraform:")
    if "--inject-error" in args:
        (repo / "terraform" / "vpc" / "broken.tf").write_text('resource "cloudstack_vpc" "broken" {\n  name = \n}\n')
        lines.append("injected: terraform/vpc/broken.tf with a syntax error")

    # README 2: the exact commands, run from the repository folder
    step("README 2: terraform -chdir=terraform/vpc init", ["terraform", "-chdir=terraform/vpc", "init", "-input=false", "-no-color"],
         repo, env, must_show="Terraform has been successfully initialized")
    step("README 2: terraform -chdir=terraform/vpc fmt -check", ["terraform", "-chdir=terraform/vpc", "fmt", "-check"], repo, env)
    step("README 2: terraform -chdir=terraform/vpc validate", ["terraform", "-chdir=terraform/vpc", "validate", "-no-color"],
         repo, env, must_show="Success!")
    step("README 2: tflint --chdir=terraform/vpc", ["tflint", "--chdir=terraform/vpc"], repo, env)
    if "--plan" in args:
        step("README 2: python -I tf_vpc.py plan (plan + 4 policies)", [*py, work / "tf_vpc.py", "plan", "fresh"], repo, env,
             verdict="pass")
    # README 3-A: new build without touching a VM
    step("README 3-A: deploy_vpc.py --prepare-only (new CA and tokens)", [*py, work / "deploy_vpc.py", "--prepare-only"],
         repo, env, must_show="new tokens")
    step("README 3-A: deploy_vpc.py --rehearsal (write/read on loopback)", [*py, work / "deploy_vpc.py", "--rehearsal"],
         repo, env, must_show="'replica_has_event': True")

lines.append(f"failed steps: {failures or 'none'}; nothing was applied")
out.parent.mkdir(parents=True, exist_ok=True)
out.write_text("\n".join(lines) + "\n", encoding="utf-8")
print(lines[-1])
sys.exit(1 if failures else 0)
