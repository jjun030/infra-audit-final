"""Resilience rounds for the two-store deployment.

  python tools/school-resilience.py vpn --config CLIENT.json --round 1

vpn: a simulated loss of the operator's VPN path. Inside this process only, connections to the collectors are
sent to a local socket that never answers. The VPN, the VMs and their firewalls are not touched.
CLIENT.json sits in <work>/pki, next to <work>/nodes.py (tools/school).
"""
import argparse
import datetime as dt
import importlib.util
import json
import socket
import sys
import time
import uuid
from contextlib import closing
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("school_experiment", ROOT / "tools" / "school-experiment.py")
school = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = school
spec.loader.exec_module(school)

JOURNALS = {"primary": ("store", "/var/lib/infra-audit/events.db"),
            "replica": ("collector-2", "/var/lib/infra-audit-store/events.db"),
            "backup": ("collector-1", "/var/lib/auditlab-backup/events-mirror.db")}
FIND = """import json, sqlite3, sys
db = sqlite3.connect('file:' + sys.argv[1] + '?mode=ro', uri=True)
print(json.dumps([i for i in json.load(sys.stdin) if db.execute('select 1 from events where id=?', (i,)).fetchone()]))"""


def use_layout(cfg):
    """The VPC client file names where each journal lives; the shared-network layout is the default."""
    layout = cfg.get("layout")
    if layout:
        JOURNALS.clear()
        JOURNALS.update({label: tuple(where) for label, where in layout["journals"].items()})


def locate(nodes, ids):
    found = {}
    for label, (role, path) in JOURNALS.items():
        result = nodes.ssh(role, "sudo", "python3", "-c", FIND, path, data=json.dumps(sorted(ids)).encode())
        found[label] = sorted(json.loads(result.stdout))
    return found


class Outage:
    """Redirect this process's connections for some hosts to a listener that accepts and stays silent."""

    def __init__(self, urls):
        self.hosts = {urlsplit(url).hostname for url in urls}
        self.real, self.attempts = socket.create_connection, 0

    def __enter__(self):
        self.sink = socket.socket()
        self.sink.bind(("127.0.0.1", 0))
        self.sink.listen(128)
        where = self.sink.getsockname()

        def connect(address, *args, **kwargs):
            if address[0] in self.hosts:
                self.attempts += 1
                address = where
            return self.real(address, *args, **kwargs)

        socket.create_connection = connect
        return self

    def __exit__(self, *_):
        socket.create_connection = self.real
        self.sink.close()


def vpn(target, nodes, number, before=50, during=200, interval=.2):
    run_id = f"{dt.datetime.now(dt.timezone.utc):%Y%m%dT%H%M%S%fZ}-vpn-r{number}"
    session, urls = "run-" + uuid.uuid4().hex[:16], list(target.collectors.values())
    spool = target.spools / f"{run_id}.db"
    sender = school.Sender(str(spool), urls, target.write_token, target.ca)
    rows, timeline, marks, origin = [], [], {}, time.perf_counter()

    def mark(step):
        marks[step] = time.perf_counter() - origin
        timeline.append(dict(step=step, utc=school.now(), t_s=marks[step]))

    def enqueue(phase, index):
        item = dict(id=uuid.uuid4().hex, session=session, action="test", result="ok", at=school.now())
        sender.enqueue(item)
        row = dict(phase=phase, index=index, id=item["id"], queued_s=time.perf_counter() - origin,
                   attempted=0, acked=0, attempts=0)
        rows.append(row)
        return item, row

    def attempt(item, row, first):
        ok, tries = sender.deliver(item, first)
        row.update(attempted=1, acked=int(ok), attempts=tries)

    school.wait_ready(target, school.ssl.create_default_context(cafile=target.ca))
    mark("started")
    for index in range(before):
        attempt(*enqueue("before_outage", index), index % len(urls))
        time.sleep(interval)
    with Outage(urls) as cut:
        mark("outage_started")
        for index in range(during):
            item, row = enqueue("during_outage", index)
            if index % 20 == 0:
                attempt(item, row, 0)  # a real timeout against the silent path
            time.sleep(interval)
        mark("outage_ended")
    peak = sender.spooled()
    sender = school.Sender(str(spool), urls, target.write_token, target.ca)  # as after a restart of the sender
    first_pass = sender.drain()
    mark("all_resent")
    deadline = time.monotonic() + 90
    while sender.spooled() and time.monotonic() < deadline:
        time.sleep(1)
        sender.drain()
    mark("spool_empty" if not sender.spooled() else "spool_not_empty")

    sent = {row["id"] for row in rows}
    while True:
        found = locate(nodes, sent)
        if all(set(found[label]) == sent for label in JOURNALS) or time.monotonic() > deadline:
            break
        time.sleep(5)
    mark("ids_checked")
    cut_rows = [row for row in rows if row["phase"] == "during_outage"]
    metrics = dict(
        run_id=run_id, name=f"vpn-r{number}", environment="school", fault="vpn-path-simulated-in-client",
        firewall_changed=False, sent=len(sent), outage_s=marks["outage_ended"] - marks["outage_started"],
        blocked_connection_attempts=cut.attempts, acked_during_outage=sum(row["acked"] for row in cut_rows),
        peak_spool=peak, resend_failed=sum(not ok for ok, _ in first_pass),
        reconnect_to_resent_s=marks["all_resent"] - marks["outage_ended"],
        reconnect_to_spool_empty_s=(marks["spool_empty"] - marks["outage_ended"]) if "spool_empty" in marks else None,
        spool_pending=sender.spooled(), missing={label: len(sent - set(ids)) for label, ids in found.items()},
        missing_after_replay=len(sent - set(found["primary"])),
        duplicate_rows={label: len(ids) - len(set(ids)) for label, ids in found.items()})
    misses = []
    if any(metrics["missing"].values()) or any(metrics["duplicate_rows"].values()):
        misses.append("missing or duplicate events")
    if metrics["spool_pending"]:
        misses.append("spool not empty")
    if metrics["acked_during_outage"] or not cut.attempts:
        misses.append("the path was not cut")
    metrics["slo_misses"] = misses
    return run_id, rows, metrics, dict(session=session, sent=sorted(sent), found=found), timeline


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=("vpn",))
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--round", type=int, default=1)
    parser.add_argument("--repeats", type=int, default=1)
    args = parser.parse_args()
    sys.path.insert(0, str(args.config.resolve().parent.parent))
    import nodes

    target = school.Remote(args.config)
    use_layout(target.cfg)
    for number in range(args.round, args.round + args.repeats):
        result = vpn(target, nodes, number)
        school.save(ROOT / "evidence" / "school" / "resilience", result)
        m = result[2]
        print(f"round {number}: outage {m['outage_s']:.1f} s, spool {m['peak_spool']}, resent in "
              f"{m['reconnect_to_resent_s']:.1f} s, missing {m['missing']}, pending {m['spool_pending']}", flush=True)


if __name__ == "__main__":
    main()
