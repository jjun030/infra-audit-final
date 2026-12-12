"""Restore the pre-destroy journal on the recreated store, then prove it by IDs and a real agent event."""
import base64
import hashlib
import json
import sqlite3
import ssl
import sys
import time
import uuid
from contextlib import closing
from pathlib import Path

work = Path(__file__).resolve().parent
sys.path.insert(0, str(work))
import nodes  # noqa: E402

sys.path.insert(0, str(nodes.ROOT / "app"))
from service import now, request  # noqa: E402

source = work / (sys.argv[1] if len(sys.argv) > 1 else "pre-destroy-events.db")
data = source.read_bytes()
with closing(sqlite3.connect(source)) as db:
    before = {r[0] for r in db.execute("SELECT id FROM events")}
began = time.monotonic()
nodes.ssh("store", "sudo", "systemctl", "stop", "infra-audit")
script = ("d=/var/lib/private/infra-audit; a=/root/fresh-$(date +%s); mkdir $a; mv $d/events.db* $a/; "
          "base64 -d > $d/events.db && chown --reference=$d $d/events.db && chmod 600 $d/events.db")
nodes.ssh("store", "sudo", "sh", "-c", script, data=base64.b64encode(data), timeout=180)
nodes.ssh("store", "sudo", "systemctl", "start", "infra-audit")

client = json.loads((work / "pki" / "client.json").read_text())
tls = ssl.create_default_context(cafile=client["ca"])
urls = client["collectors"]
for url in urls.values():
    for _ in range(120):
        try:
            if request(url + "/summary", "GET", client["read_token"], context=tls, timeout=4)[0] == 200:
                break
        except OSError:
            pass
        time.sleep(.5)
    else:
        raise SystemExit("restored service did not answer")


def stored():
    program = ("import json,sqlite3\n"
               "db=sqlite3.connect('file:/var/lib/infra-audit/events.db?mode=ro',uri=True)\n"
               "print(json.dumps([r[0] for r in db.execute('SELECT id FROM events')]))")
    return json.loads(nodes.ssh("store", "sudo", "python3", "-c", program).stdout)


after = stored()
print("restore seconds", round(time.monotonic() - began, 2))
print("backup ids", len(before), "restored rows", len(after),
      "missing", len(before - set(after)), "duplicates", len(after) - len(set(after)))

# A real, harmless task done by the coding agent: read the dashboard source and check its route.
fixture = (nodes.ROOT / "app" / "dashboard.html").read_text("utf-8")
session = "claude-" + hashlib.sha256(b"88d795ac-8f0a-4bca-a72a-8f399b5e1358").hexdigest()[:24]
event = dict(id=uuid.uuid4().hex, session=session, action="read_fixture",
             result="ok" if "/summary" in fixture else "failed", at=now())
first, second = list(urls.values())
print("agent task read_fixture result", event["result"], "session", session)
print("agent event via collector-1 HTTP", request(first + "/events", "POST", client["write_token"], event, context=tls)[0])
print("summary via collector-2 HTTP", request(second + "/summary", "GET", client["read_token"], context=tls)[0])
print("agent event id", event["id"], "stored", event["id"] in stored())
