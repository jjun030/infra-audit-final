import datetime
import json
import os
import pathlib
import re
import subprocess
import sys
root = pathlib.Path.cwd()
if len(sys.argv) < 3 or not re.fullmatch(r"[A-Za-z0-9_-]{1,48}", sys.argv[1]):
    raise SystemExit("Usage: python tools/capture-stage.py STAGE PROGRAM [ARGS...]")
label, *args = sys.argv[1:]
# 2026-12-09: a screen that prints credentials is never captured (tools/share_safe.py keeps the list).
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from share_safe import refused  # noqa: E402
why = refused(args)
if why:
    print(json.dumps(dict(Label=label, Screenshot=False, Refused=why,
                          Detail="credential screens are not captured; run it privately")))
    raise SystemExit(3)
stage = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%S%fZ") + "-" + label
out = root / "evidence" / "cmd" / stage
out.mkdir(parents=True)
work = root / ".work"
work.mkdir(exist_ok=True)
job = work / (stage + ".json")
job.write_text(json.dumps(dict(Label=label,Out=str(out),Title="DKU-" + stage,Args=args)), encoding="utf-8")
recorder = root / "tools" / "cmd-shot-x64.exe"
host = pathlib.Path(os.environ["SystemRoot"]) / "System32" / "conhost.exe"
try:
    proc = subprocess.run([host, recorder, "--inside", job], timeout=900)
    meta = out / (label + ".json")
    if not meta.exists():
        meta.write_text(json.dumps(dict(Label=label, Screenshot=False, LauncherExitCode=proc.returncode, Detail="Console worker produced no receipt. Command exit unknown."),indent=2))
    receipt = json.loads(meta.read_text())
    print(meta.read_text())
    raise SystemExit(int(not receipt.get("Screenshot") or receipt.get("ExitCode") != 0))
finally:
    job.unlink(missing_ok=True)


