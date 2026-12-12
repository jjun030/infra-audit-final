"""How expensive is /summary's query as the journal grows? Uses a throwaway copy on the store."""
import sys
from pathlib import Path

work = Path(__file__).resolve().parent
sys.path.insert(0, str(work))
import nodes  # noqa: E402

PROGRAM = r'''
import os, sqlite3, tempfile, time
src = sqlite3.connect("file:/var/lib/infra-audit/events.db?mode=ro", uri=True)
total = src.execute("select count(*) from events").fetchone()[0]
Q = "SELECT count(*), coalesce(sum(denied),0), max(heartbeat) FROM events"
print("journal rows", total)
with tempfile.TemporaryDirectory() as d:
    path = os.path.join(d, "probe.db")
    dst = sqlite3.connect(path)
    src.backup(dst)
    for rows in (total, 35000, 10000, 1000):
        if rows > total:
            continue
        dst.execute("delete from events where rowid > ?", (rows,))
        dst.commit()
        samples = []
        for _ in range(60):
            c = sqlite3.connect(path)
            t = time.perf_counter()
            c.execute(Q).fetchone()
            samples.append((time.perf_counter() - t) * 1000)
            c.close()
        samples.sort()
        cost = samples[30]
        print(f"rows={rows:6d} summary_query_median_ms={cost:.2f} one_cpu_ceiling_reads_per_s={1000/cost:.0f}")
    print("plan", [r[-1] for r in dst.execute("EXPLAIN QUERY PLAN " + Q)])
    dst.close()
'''
print(nodes.ssh("store", "sudo", "python3", "-c", PROGRAM, timeout=180).stdout.decode().strip())
