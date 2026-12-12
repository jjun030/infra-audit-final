"""Live failover demonstration on the school VMs, with the app's real Sender."""
import json
import ssl
import sys
import threading
import time
import uuid
from pathlib import Path

work = Path(__file__).resolve().parent
sys.path.insert(0, str(work))
import nodes  # noqa: E402

sys.path.insert(0, str(nodes.ROOT / "app"))
from sender import Sender  # noqa: E402
from service import now, request  # noqa: E402

client = json.loads((work / "pki" / "client.json").read_text())
names = list(client["collectors"])
urls = list(client["collectors"].values())
session = "demo-" + uuid.uuid4().hex[:12]
sender = Sender(str(work / "pki" / "spool" / f"{session}.db"), urls, client["write_token"], client["ca"], retain=False)
status = {"text": "both collectors running"}


def fault():
    time.sleep(12)
    status["text"] = "stopping collector-1"
    nodes.ssh("collector-1", "sudo", "systemctl", "stop", "infra-audit")
    status["text"] = "collector-1 DOWN"
    time.sleep(22)
    status["text"] = "starting collector-1"
    nodes.ssh("collector-1", "sudo", "systemctl", "start", "infra-audit")
    status["text"] = "collector-1 RECOVERED"


print("auditlab failover demo | 1 event per 1.5 s | first try always collector-1", flush=True)
worker = threading.Thread(target=fault)
worker.start()
sent, began = [], time.monotonic()
try:
    for index in range(36):
        time.sleep(max(0, began + index * 1.5 - time.monotonic()))
        item = dict(id=uuid.uuid4().hex, session=session, action="test", result="ok", at=now())
        sender.enqueue(item)
        tick = time.monotonic()
        ok, attempts = sender.deliver(item, 0)
        via = names[attempts - 1] if ok else "spool"
        sent.append(item["id"])
        print(f"{time.monotonic() - began:5.1f}s  event {index + 1:2d}  {'SAVED' if ok else 'QUEUED'} via {via:<12}"
              f" {1000 * (time.monotonic() - tick):6.0f} ms  [{status['text']}]", flush=True)
finally:
    worker.join()
sender.drain()
program = ("import json,sqlite3,sys\n"
           "db=sqlite3.connect('file:/var/lib/infra-audit/events.db?mode=ro',uri=True)\n"
           "print(json.dumps([e['id'] for e in (json.loads(r[0]) for r in db.execute('SELECT body FROM events')) "
           "if e['session']==sys.argv[1]]))")
stored = json.loads(nodes.ssh("store", "sudo", "python3", "-c", program, session).stdout)
print(f"RESULT sent={len(sent)} stored={len(stored)} missing={len(set(sent) - set(stored))} "
      f"duplicates={len(stored) - len(set(stored))}", flush=True)
