"""Recompute an open-loop capacity run from requests.csv and ids.json, offline."""
import argparse
import csv
import json
import math
from pathlib import Path


def p95(values):
    return sorted(values)[math.ceil(len(values) * 0.95) - 1]


def summarize(folder):
    with (folder / "requests.csv").open(encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.DictReader(handle))
    ids = json.loads((folder / "ids.json").read_text(encoding="utf-8-sig"))
    metrics = json.loads((folder / "metrics.json").read_text(encoding="utf-8-sig"))
    if not rows or any(row["success"] not in ("0", "1") for row in rows):
        raise ValueError("empty requests.csv or invalid success values")
    failures = sum(row["success"] == "0" for row in rows)
    first_failed = sum(row["success"] == "0" or int(row["attempts"]) > 1 for row in rows)
    writes = [row for row in rows if row["mode"] == "write"]
    stored = set(ids["stored"])
    sent = {row["id"] for row in writes}
    if sent != set(ids["sent"]) or len(writes) != len(sent):
        raise ValueError("CSV write IDs and ids.json disagree")
    span = max(float(row["completed_s"]) for row in rows)
    elapsed_rate = (len(rows) - failures) / span
    values = dict(run_id=metrics["run_id"], requests=len(rows), writes=len(writes), reads=len(rows)-len(writes),
                  successes=len(rows)-failures, elapsed_s=span, avg_rps=elapsed_rate,
                  first_http_failures=first_failed, first_failure_percent=100*first_failed/len(rows),
                  failures_after_routing=failures, error_percent=100*failures/len(rows),
                  p95_ms=p95([float(row["latency_ms"]) for row in rows]),
                  p95_from_schedule_ms=p95([float(row["from_schedule_ms"]) for row in rows]),
                  p95_start_delay_ms=p95([float(row["start_delay_ms"]) for row in rows]),
                  missing_after_replay=len(sent-stored), unexpected=len(stored-sent),
                  duplicate_rows=len(ids["stored"])-len(stored))
    checks = ("requests", "writes", "avg_rps", "error_percent", "p95_ms", "p95_from_schedule_ms",
              "p95_start_delay_ms", "missing_after_replay", "duplicate_rows", "unexpected")
    values["metrics_mismatch"] = [key for key in checks if key not in metrics or not
                                  math.isclose(values[key], metrics[key], rel_tol=1e-7, abs_tol=1e-6)]
    return values


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run_folder", type=Path)
    summary = summarize(parser.parse_args().run_folder)
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    raise SystemExit(1 if summary["metrics_mismatch"] else 0)
