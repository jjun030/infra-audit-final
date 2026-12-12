"""Read/write check after the replication rollout: a write through each collector, then where the IDs are."""
import json
import ssl
import sys
import time
import uuid
from pathlib import Path

work = Path(__file__).resolve().parent
sys.path.insert(0, str(work))
import nodes  # noqa: E402

sys.path.insert(0, str(nodes.ROOT / "app"))
from service import now, request  # noqa: E402

JOURNALS = {"primary": ("store", "/var/lib/infra-audit/events.db"),
            "replica": ("collector-2", "/var/lib/infra-audit-store/events.db"),
            "backup": ("collector-1", "/var/lib/auditlab-backup/events-mirror.db")}
FIND = """import json, sqlite3, sys
db = sqlite3.connect('file:' + sys.argv[1] + '?mode=ro', uri=True)
print(json.dumps([bool(db.execute('select 1 from events where id=?', (i,)).fetchone()) for i in sys.argv[2:]]))"""

client = json.loads((work / "pki" / "client.json").read_text())
tls = ssl.create_default_context(cafile=client["ca"])
sent = {}
for role, url in client["collectors"].items():
    event = dict(id=uuid.uuid4().hex, session="deploy-check", action="test", result="ok", at=now())
    print(role, "write HTTP", request(url + "/events", "POST", client["write_token"], event, context=tls, timeout=4)[0])
    sent[role] = event
time.sleep(4)
for role, event in sent.items():
    status, body = request(client["collectors"][role] + "/events", "POST", client["write_token"], event,
                           context=tls, timeout=4)
    print(role, "repeat HTTP", status, "on a second VM:", body.get("backed"))
deadline = time.monotonic() + 40
while True:
    found = {}
    for label, (role, path) in JOURNALS.items():
        found[label] = json.loads(nodes.ssh(role, "sudo", "python3", "-c", FIND, path,
                                            *[e["id"] for e in sent.values()]).stdout)
    if all(all(v) for v in found.values()) or time.monotonic() > deadline:
        break
    time.sleep(5)
print("present", found)
replica = f"https://{nodes.addresses()['collector-2']}:9443/health"
for role in ("store", "collector-1"):
    code = nodes.ssh(role, "curl", "-fsS", "--max-time", "4", "--cacert", "/etc/infra-audit/ca.pem", replica,
                     check=False).returncode
    print(role, "-> replica reachable:", code == 0)
