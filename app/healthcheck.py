"""Readiness check for a systemd timer: a failed unit plus a searchable ALERT line in the journal.

  python3 healthcheck.py CONFIG

A collector is ready only if it can also reach the store, so /summary is checked rather than /health.
This cannot report the loss of the VM it runs on.
"""
import json
import sys
from pathlib import Path

from service import request


def check(cfg):
    base = f"https://{cfg['bind']}:{cfg['port']}"
    collector = cfg["role"] != "store"
    path, token = ("/summary", cfg["read_token"]) if collector else ("/health", "")
    try:
        status, _ = request(base + path, "GET", token, ca=cfg["ca"], timeout=4)
    except Exception as error:
        return False, type(error).__name__
    if status != 200:
        return False, f"HTTP {status}"
    # A collector also watches each store, because failover hides a dead one and a dead VM cannot report itself.
    for number, store in enumerate(cfg.get("stores", []) if collector else [], 1):
        try:
            if request(store + "/health", "GET", "", ca=cfg["ca"], timeout=3)[0] != 200:
                return False, f"degraded store-{number}"
        except Exception as error:
            return False, f"degraded store-{number} {type(error).__name__}"
    return True, f"HTTP {status}"


if __name__ == "__main__":
    settings = json.loads(Path(sys.argv[1]).read_text())
    ready, detail = check(settings)
    print(f"{'OK' if ready else 'ALERT'} auditlab role={settings['role']} {detail}", flush=True)
    raise SystemExit(0 if ready else 1)
