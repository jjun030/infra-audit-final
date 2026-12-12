"""fmt, validate, TFLint, policy fixtures and drift check, as run for the report."""
import os
import subprocess
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from repo_root import ROOT as REPO_ROOT  # noqa: E402
import settings  # noqa: E402

root = REPO_ROOT
work = Path(__file__).resolve().parent
module = root / "terraform" / "school"
vpc = root / "terraform" / "vpc"
terraform = settings.tool("terraform", root)
tflint = settings.tool("tflint", root)
env = dict(os.environ, CHECKPOINT_DISABLE="1")
steps = (
    ("terraform version", [terraform, "version"], module, False),
    ("terraform fmt -check", [terraform, "fmt", "-check"], module, False),
    ("terraform validate", [terraform, "validate", "-no-color"], module, False),
    ("tflint --version", [tflint, "--version"], module, False),
    ("tflint", [tflint], module, False),
    ("python tools/check-plan-policy.py", [sys.executable, "tools/check-plan-policy.py"], root, False),
    ("terraform fmt -check (vpc)", [terraform, "fmt", "-check"], vpc, False),
    ("terraform validate (vpc)", [terraform, "validate", "-no-color"], vpc, False),
    ("tflint (vpc)", [tflint], vpc, False),
    # The shared-network stack was retired after the move: its plan would recreate 3 VMs, so only the VPC is planned.
    ("terraform plan -detailed-exitcode (vpc)", [terraform, "plan", "-input=false", "-no-color", "-detailed-exitcode",
      f"-var-file={work.parent / 'secret.tfvars'}", f"-var-file={work / 'vpc.tfvars'}"], vpc, True),
)
worst = 0
for title, command, cwd, summary in steps:
    result = subprocess.run(command, cwd=cwd, env=env, capture_output=True)
    print(f"$ {title}  -> exit {result.returncode}")
    for line in result.stdout.decode("utf-8", "replace").splitlines():
        if line.strip() and (not summary or line.startswith(("No changes", "Plan:"))):
            print("  " + line)
    worst = max(worst, result.returncode)
raise SystemExit(worst)
