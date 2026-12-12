"""Where do new writes from the plain sender CLI land? One CLI process per event, as an agent hook would run it.

  python tools/sender-spread.py local  --sender app/sender.py --out evidence/local/20-sender-spread/after.json
  python tools/sender-spread.py school --config CLIENT.json  --out evidence/school/vpc-sender-spread.json

local: two local TLS endpoints that acknowledge every event; runs with both up, then with the first one down.
school: the deployed collectors through port forwarding; healthy collectors only (no service is stopped),
then the IDs are looked up on the primary store.
"""
import argparse
import collections
import json
import statistics
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "app"), str(ROOT / "tools")]
from service import now  # noqa: E402


def run_cli(sender, config, spool, folder, count, session):
    rows = []
    for index in range(count):
        item = dict(id=uuid.uuid4().hex, session=session, action="test", result="ok", at=now())
        path = folder / f"{index}.json"
        path.write_text(json.dumps(item))
        began = time.perf_counter()
        done = subprocess.run([sys.executable, str(sender), str(config), str(spool), "--event", str(path)],
                              capture_output=True, text=True, timeout=60, cwd=ROOT)
        took = (time.perf_counter() - began) * 1000
        out = json.loads(done.stdout.strip().splitlines()[-1])
        rows.append(dict(id=item["id"], exit=done.returncode, delivered=out["delivered"],
                         accepted_by=out.get("accepted_by"), process_ms=round(took, 1)))
    return rows


def summary(rows, hits=None):
    by = collections.Counter()
    for row in rows:
        for endpoint, n in (row["accepted_by"] or {}).items():
            by[endpoint] += n
    result = dict(events=len(rows), delivered=sum(r["delivered"] for r in rows),
                  failed_processes=sum(r["exit"] != 0 for r in rows),
                  median_process_ms=statistics.median(r["process_ms"] for r in rows))
    if hits is not None:  # what the endpoints themselves saw: covers senders that do not report it
        result["received_by_endpoint"] = hits
    else:
        result["accepted_by_endpoint"] = dict(sorted(by.items()))
    return result


def local(args):
    sys.path.insert(0, str(ROOT / "tests"))
    from experiment import Lab
    from test_sender_spread import Recorder

    with tempfile.TemporaryDirectory(prefix="auditlab-spread-") as folder:
        folder = Path(folder)
        lab = Lab(folder)
        one, two = Recorder(str(lab.cert), str(lab.key)), Recorder(str(lab.cert), str(lab.key))
        config = folder / "client.json"
        config.write_text(json.dumps(dict(endpoints=[one.url, two.url], token="t", ca=str(lab.cert), retain=False)))
        healthy = run_cli(args.sender, config, folder / "spool.db", folder, args.count, "spread-healthy")
        hits = {"1": len(one.ids), "2": len(two.ids)}
        one.shutdown()
        one.server_close()
        two.ids.clear()
        down = run_cli(args.sender, config, folder / "spool2.db", folder, args.count, "spread-one-down")
        sent = [r["id"] for r in down]
        result = dict(sender=str(args.sender), healthy=summary(healthy, hits),
                      first_down=dict(summary(down, {"1": 0, "2": len(two.ids)}),
                                      missing=len(set(sent) - set(two.ids)), duplicates=len(two.ids) - len(set(two.ids))))
        two.shutdown()
    return result


def school(args):
    client = json.loads(args.config.read_text())
    with tempfile.TemporaryDirectory(prefix="auditlab-spread-") as folder:
        folder = Path(folder)
        config = folder / "client.json"
        config.write_text(json.dumps(dict(endpoints=list(client["collectors"].values()), token=client["write_token"],
                                          ca=client["ca"], retain=False)))
        session = "spread-" + uuid.uuid4().hex[:12]
        rows = run_cli(ROOT / "app" / "sender.py", config, folder / "spool.db", folder, args.count, session)
    sys.path.insert(0, str(args.config.resolve().parent.parent))
    import nodes
    find = ("import json, sqlite3, sys\ndb = sqlite3.connect('file:/var/lib/infra-audit/events.db?mode=ro', uri=True)\n"
            "print(json.dumps([r[0] for r in db.execute('select id from events where id in (%s)' % ','.join('?' * len(sys.argv[1:])), sys.argv[1:])]))")
    sent = [r["id"] for r in rows]
    stored = json.loads(nodes.ssh("store", "sudo", "python3", "-c", find, *sent).stdout)
    return dict(collectors=list(client["collectors"]), result=summary(rows),
                missing=len(set(sent) - set(stored)), duplicates=len(stored) - len(set(stored)))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=("local", "school"))
    parser.add_argument("--sender", type=Path, default=ROOT / "app" / "sender.py")
    parser.add_argument("--config", type=Path)
    parser.add_argument("--count", type=int, default=20)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    result = local(args) if args.mode == "local" else school(args)
    result["measured_at"] = now()
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
