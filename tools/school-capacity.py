"""Open-loop capacity rounds from this PC over the VPN. Adds no VM and no firewall rule.

  python tools/school-capacity.py --config CLIENT.json --step 240x60 --step 240x300 [--label LABEL]

Assumed workload for 100 users: 3 agents each, one event every 5 s, three reads per write = 240 requests/s.
Latency counts from the scheduled start, so waiting inside the generator is not hidden.

Each metrics.json records two different rates:
- planned_peak_rps: the 100-user assumption above (240), the same for every run;
- offered_rps: the rate this run actually sent (240, 300, ..., 540).
Runs saved before 2026-12-05 stored the planned peak under the name target_rps, so a 480 RPS run read
"target_rps": 240. Nothing read that field; the report used offered_rps. Read old and new files with planned_peak().
"""
import argparse
import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("school_experiment", ROOT / "tools" / "school-experiment.py")
school = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = school
spec.loader.exec_module(school)

USERS, AGENTS, WRITE_EVERY_S, READS_PER_WRITE = 100, 3, 5, 3
PLANNED_PEAK_RPS = USERS * AGENTS / WRITE_EVERY_S * (1 + READS_PER_WRITE)


def rates(offered):
    """The rate fields one run records: the planned 100-user peak (constant) and the rate this run offered."""
    return dict(assumed_users=USERS, planned_peak_rps=PLANNED_PEAK_RPS, offered_rps=offered,
                offered_of_planned=offered / PLANNED_PEAK_RPS)


def planned_peak(metrics):
    """Planned peak from either format (old files: target_rps)."""
    return metrics.get("planned_peak_rps", metrics.get("target_rps"))


def capacity(target, label, rate, seconds):
    result = school.run(target, f"capacity-{label}-{rate}rps-{seconds}s", rate * seconds, 160, reads=True,
                        rate=rate, processes=4)
    rows, metrics = result[1], result[2]
    for row in rows:
        row["from_schedule_ms"] = (row["completed_s"] - row["index"] / rate) * 1000
        row["start_delay_ms"] = (row["started_s"] - row["index"] / rate) * 1000
    p95 = school.percentile([row["from_schedule_ms"] for row in rows])
    late = school.percentile([row["start_delay_ms"] for row in rows])
    achieved = metrics["avg_rps"]
    metrics.update(**rates(rate), seconds=seconds, loadgen="operator PC over VPN",
                   p95_from_schedule_ms=p95, p95_start_delay_ms=late, achieved_of_offered_percent=100 * achieved / rate)
    misses = metrics["slo_misses"]
    if p95 > 2000 and "p95 > 2000 ms" not in misses:
        misses.append("p95 > 2000 ms")
    if achieved < .95 * rate:
        misses.append("under 95% of the offered rate")
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--step", action="append", required=True, help="RPSxSECONDS, may be repeated")
    parser.add_argument("--label", default="two-way")
    parser.add_argument("--out", type=Path, default=ROOT / "evidence" / "school" / "resilience",
                        help="destination for new run folders (default keeps the historical location)")
    args = parser.parse_args()
    target = school.Remote(args.config)
    for step in args.step:
        rate, seconds = map(int, step.split("x"))
        result = capacity(target, args.label, rate, seconds)
        school.save(args.out, result)
        m = result[2]
        print(f"offered {rate}/s, served {m['avg_rps']:.1f}/s, p95 from schedule {m['p95_from_schedule_ms']:.0f} ms, "
              f"errors {m['error_percent']:.2f}%, generator delay p95 {m['p95_start_delay_ms']:.0f} ms", flush=True)


if __name__ == "__main__":
    main()
