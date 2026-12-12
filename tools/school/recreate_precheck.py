"""Everything about the final recreate that can be proven without deleting or creating anything.

  python -I recreate_precheck.py

1. copy the primary journal to this PC and reconcile it with every recorded run
2. rehearse the restore on loopback: serve the copy, pull it into an empty journal, compare IDs
3. plan the destroy and, from an empty state, the create. Neither plan is saved or applied.
"""
import contextlib
import hashlib
import json
import os
import re
import shutil
import socket
import sqlite3
import ssl
import subprocess
import sys
import tempfile
import time
from pathlib import Path

work = Path(__file__).resolve().parent
sys.path.insert(0, str(work))
import nodes  # noqa: E402
import settings  # noqa: E402

root = nodes.ROOT
sys.path.insert(0, str(root / "app"))
import backup  # noqa: E402
from service import request  # noqa: E402

EXPORT = """import gzip, shutil, sqlite3, sys, tempfile
with tempfile.TemporaryDirectory() as folder:
    s = sqlite3.connect('file:/var/lib/infra-audit/events.db?mode=ro', uri=True)
    d = sqlite3.connect(folder + '/copy.db')
    s.backup(d)
    d.close()
    with gzip.GzipFile(fileobj=sys.stdout.buffer, mode='wb', compresslevel=1) as out:
        shutil.copyfileobj(open(folder + '/copy.db', 'rb'), out)"""


def ids(path):
    with contextlib.closing(sqlite3.connect(path)) as db:
        assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        return {row[0] for row in db.execute("SELECT id FROM events")}


began = time.monotonic()
packed = nodes.ssh("store", "sudo", "python3", "-c", EXPORT, timeout=180).stdout
import gzip  # noqa: E402

copy = work / f"final-events-{time.strftime('%Y%m%d%H%M%S')}.db"
copy.write_bytes(gzip.decompress(packed))
have = ids(copy)
print(f"backup on this PC: {copy.name} integrity ok rows {len(have)} bytes {copy.stat().st_size} "
      f"seconds {time.monotonic() - began:.1f}", flush=True)
print("sha256", hashlib.sha256(copy.read_bytes()).hexdigest()[:32], flush=True)
for group in ("raw", "followup", "resilience"):
    recorded, runs = set(), 0
    for path in (root / "evidence" / "school" / group).glob("*/ids.json"):
        item = json.loads(path.read_text("utf-8"))
        recorded |= set(item["stored"] if "stored" in item else item["found"]["primary"])
        runs += 1
    print(f"  {group}: runs {runs}, recorded ids {len(recorded)}, absent from the backup {len(recorded - have)}", flush=True)

with tempfile.TemporaryDirectory(prefix="auditlab-restore-") as folder:
    folder = Path(folder)
    shutil.copyfile(copy, folder / "restored.db")
    openssl = r"C:\Program Files\Git\ucrt64\bin\openssl.exe"
    subprocess.run([openssl, "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:P-256", "-nodes", "-days", "1",
                    "-subj", "/CN=rehearsal", "-addext", "subjectAltName=IP:127.0.0.1",
                    "-keyout", str(folder / "key.pem"), "-out", str(folder / "cert.pem")], check=True, capture_output=True)
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    cfg = dict(role="store", bind="127.0.0.1", port=port, db=str(folder / "restored.db"), ca=str(folder / "cert.pem"),
               cert=str(folder / "cert.pem"), key=str(folder / "key.pem"), heartbeat_timeout=30, cache_ttl=0,
               read_token="rehearsal-read", write_token="rehearsal-write")
    (folder / "store.json").write_text(json.dumps(cfg))
    proc = subprocess.Popen([sys.executable, str(root / "app" / "service.py"), str(folder / "store.json")])
    try:
        url, tls = f"https://127.0.0.1:{port}", ssl.create_default_context(cafile=cfg["ca"])
        for _ in range(120):
            try:
                if request(url + "/health", "GET", "", context=tls)[0] == 200:
                    break
            except OSError:
                time.sleep(.5)
        began = time.monotonic()
        result = backup.run(dict(stores=[url], ca=cfg["ca"], upstream_read=cfg["read_token"],
                                 upstream_write=cfg["write_token"]), folder / "replica")
        rebuilt = ids(result["path"])
        print(f"loopback restore: rebuilt {len(rebuilt)} missing {len(have - rebuilt)} unexpected {len(rebuilt - have)} "
              f"seconds {time.monotonic() - began:.1f}", flush=True)
    finally:
        proc.terminate()
        proc.wait(10)

    terraform = settings.tool("terraform", root)
    module = root / "terraform" / "school"
    variables = [f"-var-file={work.parent / 'secret.tfvars'}", f"-var-file={work / 'school.tfvars'}"]
    for title, extra in (("destroy", ["-destroy"]), ("create from empty state", [f"-state={folder / 'empty.tfstate'}"])):
        run = subprocess.run([terraform, "plan", "-input=false", "-no-color", "-lock=false", *extra, *variables],
                             cwd=module, env=dict(os.environ, CHECKPOINT_DISABLE="1"), capture_output=True)
        print(f"plan {title}: exit {run.returncode}", flush=True)
        for line in run.stdout.decode("utf-8", "replace").splitlines():
            if re.match(r"\s*# cloudstack_instance\.\S+ will be|Plan:", line):
                print("  " + line.strip(), flush=True)
print("NOT APPLIED. No VM was deleted or created.")
