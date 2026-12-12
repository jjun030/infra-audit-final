"""Recompute acknowledgments strictly inside each recorded school outage window."""
import csv
import json
from pathlib import Path
from collections import Counter

ROOT = Path(__file__).resolve().parents[1]
VPC = ROOT / "evidence" / "school" / "vpc"


def summarize(folder):
    marks = {m["step"]: m for m in json.loads((folder / "timeline.json").read_bytes())}
    lower, upper = marks["stopped"]["t_s"], marks["start_requested"]["t_s"]
    ids = json.loads((folder / "ids.json").read_bytes())
    with (folder / "requests.csv").open(encoding="utf-8-sig", newline="") as stream:
        during = [row for row in csv.DictReader(stream) if row["mode"] == "write"
                  and lower <= float(row["started_s"]) < upper]
    confirmed = [r for r in during if r["success"] == "1" and float(r["completed_s"]) < upper]
    by_id = {r["id"] for r in confirmed}
    if not during or len(by_id) != len(confirmed) or not by_id <= set(ids["acked"]):
        raise ValueError(f"inconsistent acknowledgments in {folder.name}")
    return dict(run=folder.name, stopped_utc=marks["stopped"]["utc"], restart_request_utc=marks["start_requested"]["utc"],
                started_in_window=len(during), acked_in_window=len(confirmed),
                per_collector=dict(Counter(row["collector"] for row in confirmed)),
                also_in_final_store=len(by_id & set(ids["stored"])),
                final_missing=len(set(ids["sent"]) - set(ids["stored"])),
                final_duplicate_rows=len(ids["stored"]) - len(set(ids["stored"])))


if __name__ == "__main__":
    runs = sorted([*VPC.glob("*-s1-c2"), *VPC.glob("*-failover-store-off-retain-r1")])
    if len(runs) != 3:
        raise SystemExit("expected two collector outages and one primary-store outage")
    print(json.dumps([summarize(run) for run in runs], indent=2))
