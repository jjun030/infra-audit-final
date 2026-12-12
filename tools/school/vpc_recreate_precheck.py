"""Before the VPC recreate: journal copy on this PC, ID reconcile, loopback restore, target list and destroy plan.

  python -I vpc_recreate_precheck.py

Deletes and creates nothing. The destroy plan is shown, not saved.
"""
import contextlib
import gzip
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
import cs_list  # noqa: E402
import nodes  # noqa: E402
import settings  # noqa: E402

assert nodes.stack() == "vpc"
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


print("## targets before (CloudStack)", flush=True)
vms = cs_list.call("listVirtualMachines", listall="true")["virtualmachine"]
mine = sorted(v["name"] for v in vms if v["name"].startswith("auditlab-vpc-"))
print(f"VMs {len(vms)}, auditlab-vpc {len(mine)}: {', '.join(mine)}; other VMs {len(vms) - len(mine)} (not targets)", flush=True)

began = time.monotonic()
copy = work / f"vpc-final-events-{time.strftime('%Y%m%d%H%M%S')}.db"
copy.write_bytes(gzip.decompress(nodes.ssh("store", "sudo", "python3", "-c", EXPORT, timeout=240).stdout))
have = ids(copy)
print(f"## journal copy on this PC: {copy.name}, integrity ok, rows {len(have)}, {copy.stat().st_size} bytes, "
      f"{time.monotonic() - began:.1f} s, sha256 {hashlib.sha256(copy.read_bytes()).hexdigest()[:16]}", flush=True)
for group in ("raw", "followup", "resilience", "vpc", "hands-on"):
    folder = root / "evidence" / ("hands-on" if group == "hands-on" else f"school/{group}")
    recorded = set()
    for path in folder.glob("*/ids.json"):
        item = json.loads(path.read_text("utf-8"))
        recorded |= set(item["stored"] if "stored" in item else item["found"]["primary"])
    print(f"  {group}: recorded ids {len(recorded)}, absent from the copy {len(recorded - have)}", flush=True)

with tempfile.TemporaryDirectory(prefix="auditlab-restore-") as folder:
    folder = Path(folder)
    shutil.copyfile(copy, folder / "restored.db")
    subprocess.run([settings.openssl(), "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:P-256", "-nodes",
                    "-days", "1", "-subj", "/CN=rehearsal", "-addext", "subjectAltName=IP:127.0.0.1",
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
        result = backup.run(dict(stores=[url], ca=cfg["ca"], upstream_read=cfg["read_token"],
                                 upstream_write=cfg["write_token"]), folder / "replica")
        rebuilt = ids(result["path"])
        print(f"## loopback restore: rebuilt {len(rebuilt)}, missing {len(have - rebuilt)}, unexpected {len(rebuilt - have)}",
              flush=True)
    finally:
        proc.terminate()
        proc.wait(10)

settings.secret()
run = subprocess.run([settings.tool("terraform", root), "plan", "-destroy", "-input=false", "-no-color",
                      "-lock=false", f"-var-file={settings.SECRET}", f"-var-file={settings.VPC_VARS}"],
                     cwd=root / "terraform" / "vpc", env=dict(os.environ, CHECKPOINT_DISABLE="1"), capture_output=True)
print(f"## destroy plan (shown, not saved, not applied): exit {run.returncode}", flush=True)
for line in run.stdout.decode("utf-8", "replace").splitlines():
    if re.match(r"\s*(# \S+ will be|Plan:)", line):
        print("  " + line.strip(), flush=True)
print("NOTHING WAS DELETED OR CREATED")
