"""Incremental off-VM backup: a mirror that pulls only new rows, plus a periodic full restore point.

  python3 backup.py CONFIG DIRECTORY
"""
import contextlib
import datetime as dt
import http.client
import json
import os
import sqlite3
import ssl
import sys
import time
from pathlib import Path
from urllib.parse import urlsplit

from service import init_db, sync_from

KEEP_FULL = 2
FULL_EVERY = 24 * 3600


def call(base, method, path, token, context, body=None):
    target = urlsplit(base)
    conn = http.client.HTTPSConnection(target.hostname, target.port, timeout=30, context=context)
    try:
        conn.request(method, path, body=body, headers={"Authorization": "Bearer " + token})
        response = conn.getresponse()
        return response.status, response.read()
    finally:
        conn.close()


def full_copy(mirror, directory):
    existing = sorted(directory.glob("full-*.db"))
    if existing and time.time() - existing[-1].stat().st_mtime < FULL_EVERY:
        return None
    partial = directory / "full.part"
    partial.unlink(missing_ok=True)
    with contextlib.closing(sqlite3.connect(mirror)) as source, contextlib.closing(sqlite3.connect(partial)) as copy:
        source.backup(copy)
        if copy.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise RuntimeError("full copy failed its integrity check")
    target = directory / f"full-{dt.datetime.now(dt.timezone.utc):%Y%m%dT%H%M%S%fZ}.db"
    os.replace(partial, target)
    for old in sorted(directory.glob("full-*.db"))[:-KEEP_FULL]:
        old.unlink()
    return target


def credentials(cfg):
    """The backup role reads new rows and confirms what it holds, both with backup_token.

    A config written before the roles were split still carries upstream_read/upstream_write; it keeps working."""
    if "backup_token" in cfg:
        return cfg["backup_token"], cfg["backup_token"]
    return cfg["upstream_read"], cfg["upstream_write"]


def run(cfg, directory):
    """Pull from every store. One unreachable store does not stop the backup of the other."""
    context = ssl.create_default_context(cafile=cfg["ca"])
    directory.mkdir(parents=True, exist_ok=True)
    mirror = directory / "events-mirror.db"
    init_db(mirror)
    result = dict(path=mirror, through=0, received=0, changed=False, failed=0)
    stores = cfg.get("stores") or [cfg["store"]]
    for peer in stores:
        try:
            position, received, changed = sync_from(mirror, peer, *credentials(cfg), context)
        except (OSError, ValueError, http.client.HTTPException) as error:
            print("ALERT backup source unreachable:", type(error).__name__, flush=True)
            result["failed"] += 1
            continue
        result["through"] = max(result["through"], position)
        result["received"] += received
        result["changed"] |= changed
    if result["failed"] == len(stores):
        raise RuntimeError("no store could be backed up")
    return result


def pull(cfg, directory):
    result = run(cfg, directory)
    return result["path"], result["through"] if result["changed"] else None


if __name__ == "__main__":
    folder = Path(sys.argv[2])
    began = time.monotonic()
    outcome = run(json.loads(Path(sys.argv[1]).read_text()), folder)
    took = time.monotonic() - began
    print(f"backup ok rows_received={outcome['received']} through={outcome['through']} seconds={took:.3f}")
    began = time.monotonic()
    made = full_copy(outcome["path"], folder)
    if made:
        print(f"full copy ok file={made.name} bytes={made.stat().st_size} seconds={time.monotonic() - began:.3f}")
