"""Run one step in a visible console and keep the same masked text as a log.

  show.py LABEL PROGRAM [ARGS...]

The caller screenshots this window; nothing is rendered to an image afterwards.
"""
import datetime
import os
import re
import subprocess
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from repo_root import ROOT as REPO_ROOT  # noqa: E402

work = Path(__file__).resolve().parent
root = REPO_ROOT
label, command = sys.argv[1], sys.argv[2:]
assert re.fullmatch(r"[A-Za-z0-9_-]{1,60}", label)
assign = lambda p: dict(re.findall(r'(?m)^\s*(\w+)\s*=\s*"([^"\r\n]*)"', p.read_text("utf-8-sig")))
secret = assign(work.parent / "secret.tfvars")
hidden = [secret["api_key"], secret["secret_key"], Path.home().name]
tokens = work / "pki" / "tokens.json"
if tokens.exists():
    hidden += re.findall(r'"([0-9a-f]{48})"', tokens.read_text())
log = []


def say(text):
    for value in hidden:
        text = text.replace(value, "****")
    text = re.sub(r"\b\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}\b", "x.x.x.x", text)
    print(text, flush=True)
    log.append(text)


stamp = lambda: datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d %H:%M:%SZ")
say(f"auditlab | {label} | started {stamp()}")
say("> " + " ".join(Path(c).name if "\\" in c else c for c in command))
proc = subprocess.Popen(command, cwd=root, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                        env=dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUNBUFFERED="1"))
for raw in proc.stdout:
    say(raw.decode("utf-8", "replace").rstrip())
code = proc.wait()
say(f"exit {code} | ended {stamp()}")
(root / "evidence" / "school" / f"{label}.txt").write_text("\n".join(log) + "\n", encoding="utf-8")
(work / f"show_{label}.done").write_text(str(code))
