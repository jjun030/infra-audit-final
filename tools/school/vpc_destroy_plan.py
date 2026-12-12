import os, re, subprocess, sys
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from repo_root import ROOT as REPO_ROOT  # noqa: E402
import settings  # noqa: E402
work = Path(__file__).resolve().parent; root = REPO_ROOT
r = subprocess.run([settings.tool("terraform", root), "plan", "-destroy", "-input=false", "-no-color", "-lock=false",
                    f"-var-file={work.parent / 'secret.tfvars'}", f"-var-file={work / 'vpc.tfvars'}"],
                   cwd=root / "terraform/vpc", env=dict(os.environ, CHECKPOINT_DISABLE="1"), capture_output=True)
print("vpc destroy plan (not saved, not applied): exit", r.returncode)
print("\n".join(l.strip() for l in r.stdout.decode("utf-8", "replace").splitlines() if re.match(r"\s*(# \S+ will be|Plan:)", l)))
