"""Exercise two collector/store pairs with separate SQLite journals on one local host.

Uses the deployed service, HTTPS sender and automatic peer replication. No routing,
firewall, VPN or school resource is modified. Run from anywhere with Python and OpenSSL.
Only event IDs, timestamps, outcome counts and test conditions are exported.
"""
import argparse
from contextlib import ExitStack
import json
import os
from pathlib import Path
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from experiment import Lab, Sender, event
from service import now


def verify_rounds():
    with tempfile.TemporaryDirectory() as folder, ExitStack() as cleanup:
        labs = {}
        for name in ("A", "B"):
            work = Path(folder) / name
            work.mkdir()
            labs[name] = Lab(work)
            cleanup.callback(labs[name].close)
        a, b = labs.values()
        # A disposable credential for localhost only. Both collectors accept the same client.
        b.cert, b.key, b.tls = a.cert, a.key, a.tls
        for role in ("write", "replication"):
            b.tokens[role] = a.tokens[role]

        def start_pair(label, peer):
            lab = labs[label]
            lab.start("store", peers=[labs[peer].urls["store"]])
            lab.start("a")

        start_pair("A", "B")
        start_pair("B", "A")
        endpoints = [a.urls["a"], b.urls["a"]]
        sender = Sender(str(Path(folder) / "client.db"), endpoints, a.tokens["write"], str(a.cert))
        expected = set()
        result = []
        for down, surviving in (("A", "B"), ("B", "A")):
            labs[down].stop("a")
            labs[down].stop("store")
            stopped = now()
            started = time.monotonic()
            records = []
            for _ in range(100):
                item = event(session="site-failover")
                sender.enqueue(item)
                ok, attempts = sender.deliver(item, first=("A", "B").index(down))
                dest = sender.last_endpoint if ok else None
                records.append(dict(id=item["id"], created=item["at"], ack_at=now() if ok else None,
                                    ack_site=surviving if dest == labs[surviving].urls["a"] else None,
                                    attempts=attempts, elapsed_s=round(time.monotonic()-started, 6)))
            ids = {r["id"] for r in records}
            expected.update(ids)
            live_rows = labs[surviving].ids()
            in_live = set(live_rows)
            for r in records:
                r["in_live_db_before_restart"] = r["id"] in in_live
            restart = now()
            start_pair(down, surviving)
            deadline = time.monotonic() + 15
            while any(set(l.ids()) != expected for l in labs.values()) and time.monotonic() < deadline:
                time.sleep(.1)
            rows = {label: lab.ids() for label, lab in labs.items()}
            final = {label: dict(missing=len(expected-set(v)), unexpected=len(set(v)-expected),
                                 duplicates=len(v)-len(set(v))) for label, v in rows.items()}
            confirmed = sum(r["ack_site"] == surviving and r["in_live_db_before_restart"] for r in records)
            first = next((r["elapsed_s"] for r in records if r["ack_site"] == surviving), None)
            passed = (len(ids) == confirmed == 100 and first is not None and first <= 2
                      and not any(any(v.values()) for v in final.values()))
            result.append(dict(stopped_site=down, surviving_site=surviving, stopped_utc=stopped,
                               restart_requested_utc=restart, confirmed_before_restart=confirmed,
                               first_ack_s=first, final_stores=final, passed=passed, events=records))
        return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    out = args.out.resolve()
    os.chdir(ROOT)
    rounds = verify_rounds()
    passed = all(r["passed"] for r in rounds)
    out.write_text(json.dumps(dict(scope="one host, separate collector and store processes, separate databases; local TLS",
                                   version=1, passed=passed, rounds=rounds), indent=2), encoding="utf-8")
    for r in rounds:
        print(r["stopped_site"], r["confirmed_before_restart"], r["first_ack_s"], r["final_stores"], r["passed"])
    sys.exit(0 if passed else 1)
