"""Runs on the temporary load generator. The job, tokens included, arrives on stdin and is never stored."""
import concurrent.futures
import json
import multiprocessing
import ssl
import sys
import time
from http.client import HTTPException

from service import request


def cpu():
    values = [int(v) for v in open("/proc/stat").readline().split()[1:9]]
    return sum(values), values[3] + values[4]


def send(task, ctx):
    index, rank, item = task
    begin, errors, ok, hit, attempts = time.monotonic(), [], False, False, 0
    for offset in range(len(ctx["urls"]) if item else 1):
        url = ctx["urls"][(rank + offset) % len(ctx["urls"])]
        attempts += 1
        try:
            status, data = request(url + ("/events" if item else "/summary"), "POST" if item else "GET",
                                   ctx["write"] if item else ctx["read"], item,
                                   timeout=1 if item else 2, context=ctx["tls"])
        except (OSError, HTTPException, ValueError) as error:
            errors.append(type(error).__name__)
            continue
        ok = status in (200, 201) and (not item or data.get("id") == item["id"])
        if ok:
            hit = data.get("cache") == "hit"
            break
        errors.append(f"HTTP{status}")
    end = time.monotonic()
    return dict(index=index, mode="write" if item else "read", id=item["id"] if item else "", success=int(ok),
                started_s=begin - ctx["started"], completed_s=end - ctx["started"], latency_ms=(end - begin) * 1000,
                attempts=attempts, cache_hit=int(hit), errors="|".join(errors))


def mixed_share(work, part, processes):
    """Deal out blocks of four (one write, three reads), so every process carries the same mix."""
    return [task for position, task in enumerate(work) if position // 4 % processes == part]


def drive(args):
    chunk, threads, ctx = args
    ctx = dict(ctx, tls=ssl.create_default_context(cafile=None, cadata=ctx["ca"]))
    time.sleep(max(0, ctx["started"] - time.monotonic()))
    with concurrent.futures.ThreadPoolExecutor(threads) as pool:
        return list(pool.map(lambda task: send(task, ctx), chunk))


def main():
    job = json.load(sys.stdin)
    work, count, processes = job.pop("work"), job.pop("workers"), job.pop("processes")
    before = cpu()
    with multiprocessing.get_context("fork").Pool(processes) as pool:
        ctx = dict(job, started=time.monotonic() + .5)  # CLOCK_MONOTONIC is shared by the forked processes
        parts = pool.map(drive, [(mixed_share(work, i, processes), count // processes, ctx) for i in range(processes)])
    after = cpu()
    rows = sorted((row for part in parts for row in part), key=lambda row: row["index"])

    # The spool equivalent: failed writes are sent again with the same IDs.
    failed = [t for t, row in zip(work, rows) if t[2] and not row["success"]]
    retry = dict(ctx, tls=ssl.create_default_context(cafile=None, cadata=ctx["ca"]))
    replayed = 0
    for _ in range(3):
        left = []
        for task in failed:
            if send(task, retry)["success"]:
                replayed += 1
            else:
                left.append(task)
        failed = left
    busy = 100 * (1 - (after[1] - before[1]) / max(1, after[0] - before[0]))
    json.dump(dict(rows=rows, cpu=busy, replayed=replayed), sys.stdout)


if __name__ == "__main__":
    main()
