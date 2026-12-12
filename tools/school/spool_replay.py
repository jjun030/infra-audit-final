"""Finish the replay of one kept spool and say where its IDs ended up. The run's own files are not changed."""
import json
import sys
import time
from pathlib import Path

work = Path(__file__).resolve().parent
sys.path.insert(0, str(work))
import nodes  # noqa: E402

sys.path.insert(0, str(nodes.ROOT / "app"))
from sender import Sender  # noqa: E402

FIND = """import json, sqlite3, sys
db = sqlite3.connect('file:' + sys.argv[1] + '?mode=ro', uri=True)
print(sum(1 for i in json.load(sys.stdin) if db.execute('select 1 from events where id=?', (i,)).fetchone()))"""
run = sorted((nodes.ROOT / "evidence" / "school" / "resilience").glob("*-" + sys.argv[1]))[-1]
client = json.loads((work / "pki" / "client.json").read_text())
sender = Sender(str(work / "pki" / "spool" / f"{run.name}.db"), list(client["collectors"].values()),
                client["write_token"], client["ca"])
print("round", sys.argv[1], "spool before", sender.spooled())
deadline = time.monotonic() + 120
while sender.spooled() and time.monotonic() < deadline:
    sender.drain()
    time.sleep(2)
print("spool after", sender.spooled())
sent = json.loads((run / "ids.json").read_text())["sent"]
time.sleep(3)
for role, path in (("store", "/var/lib/infra-audit/events.db"),
                   ("collector-2", "/var/lib/infra-audit-store/events.db"),
                   ("collector-1", "/var/lib/auditlab-backup/events-mirror.db")):
    count = nodes.ssh(role, "sudo", "python3", "-c", FIND, path, data=json.dumps(sent).encode()).stdout.decode().strip()
    print(f"auditlab-{role}: {count} of {len(sent)} IDs")
