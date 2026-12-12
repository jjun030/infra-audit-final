"""Durable HTTPS sender. Keep one active drainer per spool.

An ACK means "written on one store". With retain=True (the default) an event therefore stays in the
spool until a later drain() learns that an off-VM backup covers it. If the store was restored from an
older copy in the meantime, that same drain() writes the event again.

Each event starts at the collector picked from its own ID, so separate runs spread new writes over all
collectors with no shared state, and a retry of the same event starts at the same collector again.

Path cooldown (2026-12-09). An endpoint whose last attempt failed at the network level (timeout, refused, TLS)
is tried last for `cooldown` seconds, so while one entry path is down each new event goes straight to the other
one instead of paying the 1 s timeout first. When no endpoint is cooling down the order is exactly the ID-based
order above. A cooling endpoint is still tried when every other one fails, and the first event after the cooldown
probes it again. An HTTP answer (even 5xx) is not a path failure. cooldown=0 restores the old behaviour.

Spool copies (2026-12-06). Optionally a second spool file ("mirror") on a different storage device. enqueue()
reports the event as kept only when it is committed in every configured spool; with a mirror that means both.
If one copy is missing (the mirror write failed, or the primary is unreadable), the result says so and the CLI
exits 3, so the caller must not tell the user the event is safe. drain() reads the union of the copies that can be
opened, re-copies what one side lacks, and releases an event from every copy once a backup covers it. Without a
mirror the sender behaves as before, so an existing single spool keeps working. Two folders on one physical disk
do not protect against that disk failing; losing the PC, or both devices, still loses what was not yet sent.
"""
import collections
import concurrent.futures
import hashlib
import os
import ssl
import threading
import time
from http.client import HTTPException
from urllib.parse import urlsplit

import json
import sqlite3
from service import dbopen, pack, request, validated

SPOOL_ERRORS = (sqlite3.Error, OSError)
TABLE = "CREATE TABLE IF NOT EXISTS pending(id TEXT PRIMARY KEY, body BLOB)"


class SpoolError(RuntimeError):
    """No configured spool could keep or read the events (not the same as "nothing is waiting")."""


def same_file(a, b):
    """True when two spool paths are one real file (same path, a symlink or a hard link)."""
    try:
        return os.path.samefile(a, b)
    except OSError:
        return os.path.realpath(a) == os.path.realpath(b)


class Sender:
    def __init__(self, path, endpoints, token, ca, retain=True, mirror=None, cooldown=5.0, clock=None, standby=None):
        self.path, self.endpoints, self.token, self.retain = path, endpoints, token, retain
        self.cooldown, self.clock = float(cooldown), clock or time.monotonic
        self.down = {}  # endpoint -> clock() until which it is tried last (path cooldown)
        self.last_endpoint = None  # endpoint that acknowledged the last successful deliver()
        self.spools = [path] + ([mirror] if mirror else [])
        self.required = len(self.spools)  # copies the caller asked for
        self.lock = threading.Lock()
        self.tls = ssl.create_default_context(cafile=ca)
        self.standby_url = None
        if standby is not None:
            url = standby["url"].rstrip("/")
            parsed = urlsplit(url)
            if (parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password
                    or parsed.query or parsed.fragment or not endpoints
                    or url in {e.rstrip("/") for e in endpoints}):
                raise ValueError("standby must have a separate HTTPS endpoint")
            self.standby_url = url
            self.standby_tls = ssl.create_default_context(cafile=standby["ca"])
            self.standby_write = standby["write_token"]
            self.standby_read = standby.get("replication_token")
        self.accepted = collections.Counter()  # endpoint -> events it acknowledged in this process
        self.conflicts = []  # IDs whose copies hold different bodies; never sent, never deleted by this process
        self.unreadable = 0  # spools that could not be read in the last _union()
        opened = [spool for spool in self.spools if self._prepare(spool)]
        if not opened:
            raise SpoolError("no spool can be opened")
        # Two names for one file are one copy (2026-12-07): keep the first, so kept stays False.
        if mirror and same_file(path, mirror):
            self.spools = [path]
        self.same_file = len(self.spools) < self.required

    @staticmethod
    def _prepare(spool):
        try:
            with dbopen(spool) as db:
                db.execute(TABLE)
            return True
        except SPOOL_ERRORS:
            return False

    def _each(self, action):
        """Run action(db) on every spool that opens; return how many succeeded."""
        done = 0
        for spool in self.spools:
            try:
                with dbopen(spool) as db:
                    db.execute(TABLE)
                    action(db)
                done += 1
            except sqlite3.IntegrityError:
                raise
            except SPOOL_ERRORS:
                continue
        return done

    def first_choice(self, event_id):
        """Stable over runs and processes: the same ID always starts at the same collector."""
        return int(hashlib.sha256(event_id.encode()).hexdigest()[:8], 16) % len(self.endpoints)

    def enqueue(self, event):
        """Keep the event before any send. Returns {"status", "copies", "required", "kept"}.

        status "kept": every configured copy holds this body (a retry of the same ID and body counts as kept).
        status "partial": fewer copies than configured (a copy failed, or both names are one file).
        status "conflict": a copy already holds this ID with a different body. Nothing is written anywhere and the
        earlier record stays as it was. Raises SpoolError when no copy can be read or written."""
        if not validated(event):
            raise ValueError("invalid event")
        body = pack(event)
        with self.lock:
            existing = []

            def look(db):
                row = db.execute("SELECT body FROM pending WHERE id=?", (event["id"],)).fetchone()
                existing.append(None if row is None else bytes(row[0]))

            if not self._each(look):
                raise SpoolError("the event could not be written to any spool")
            if any(old is not None and old != body for old in existing):
                return {"status": "conflict", "copies": 0, "required": self.required, "kept": False}

            def write(db):
                row = db.execute("SELECT body FROM pending WHERE id=?", (event["id"],)).fetchone()
                if row is None:
                    db.execute("INSERT INTO pending VALUES (?,?)", (event["id"], body))
                elif bytes(row[0]) != body:  # appeared since the check (another process): never overwrite it
                    raise sqlite3.IntegrityError("conflicting body")

            try:
                copies = self._each(write)
            except sqlite3.IntegrityError:
                return {"status": "conflict", "copies": 0, "required": self.required, "kept": False}
        if not copies:
            raise SpoolError("the event could not be written to any spool")
        kept = copies == self.required
        return {"status": "kept" if kept else "partial", "copies": copies, "required": self.required, "kept": kept}

    def order(self, first):
        """Endpoints in ID-based order starting at `first`; endpoints in cooldown move to the end (stable)."""
        ring = [self.endpoints[(first + offset) % len(self.endpoints)] for offset in range(len(self.endpoints))]
        if self.standby_url:
            ring.append(self.standby_url)
        now = self.clock()
        with self.lock:
            cooling = {e for e, until in self.down.items() if until > now}
        return [e for e in ring if e not in cooling] + [e for e in ring if e in cooling]

    def deliver(self, event, first=None, acknowledged=None):
        if first is None:
            first = self.first_choice(event["id"])
        attempts = 0
        for endpoint in self.order(first):
            attempts += 1
            try:
                token, tls = ((self.standby_write, self.standby_tls) if endpoint == self.standby_url
                              else (self.token, self.tls))
                status, data = request(endpoint + "/events", "POST", token, event, timeout=1, context=tls)
            except (OSError, HTTPException, ValueError):
                if self.cooldown > 0:
                    with self.lock:
                        self.down[endpoint] = self.clock() + self.cooldown
                continue
            with self.lock:
                self.down.pop(endpoint, None)
            if status in (200, 201) and data.get("id") == event["id"]:
                with self.lock:
                    self.accepted[endpoint] += 1
                    self.last_endpoint = endpoint
                if acknowledged:
                    acknowledged(status)
                if not self.retain or (endpoint != self.standby_url and data.get("backed") is True):
                    with self.lock:
                        body = pack(event)  # only the copy that was sent; a conflicting body stays
                        self._each(lambda db: db.execute("DELETE FROM pending WHERE id=? AND body=?", (event["id"], body)))
                return True, attempts
            if status in (400, 403, 409, 413):
                break
        return False, attempts

    def sync_standby_page(self):
        """Copy one journal page from the standby DB to primary collectors. Crash retries reuse the same IDs."""
        if not self.standby_url or not self.standby_read:
            raise ValueError("standby URL and its read-only replication token are required")
        source = json.dumps([self.standby_url, sorted(self.endpoints)])
        with dbopen(self.path) as db:
            db.execute("CREATE TABLE IF NOT EXISTS standby_cursor "
                       "(source TEXT PRIMARY KEY, epoch TEXT, position INTEGER, last_id TEXT)")
            db.execute("INSERT OR IGNORE INTO standby_cursor VALUES (?, '', 0, '')", (source,))
            saved = db.execute("SELECT epoch,position,last_id FROM standby_cursor WHERE source=?", (source,)).fetchone()
        epoch, position, last_id = saved
        def read_page(position):
            status, page = request(f"{self.standby_url}/changes/{position}", "GET", self.standby_read,
                                   context=self.standby_tls, timeout=10)
            if status != 200:
                raise RuntimeError(f"standby read HTTP {status}")
            return page

        page = read_page(position)
        if epoch and (page["epoch"] != epoch or page["previous"] != last_id):
            position, last_id = 0, ""
            page = read_page(0)
        for number, event_id, body, _ in page["rows"]:
            event = json.loads(body)
            if type(number) is not int or number <= position or not validated(event) or event["id"] != event_id:
                raise ValueError("invalid standby journal record")
            # Never fail back to the standby itself, and never transfer its token to a primary.
            first = self.first_choice(event_id)
            for offset in range(len(self.endpoints)):
                endpoint = self.endpoints[(first + offset) % len(self.endpoints)]
                try:
                    status, reply = request(endpoint + "/events", "POST", self.token, event,
                                            context=self.tls, timeout=2)
                except (OSError, HTTPException):
                    continue
                if status in (200, 201) and reply.get("id") == event_id:
                    break
                if status < 500:
                    raise RuntimeError(f"primary rejected journal record: HTTP {status}")
            else:
                raise ConnectionError("no primary acknowledged the journal record")
            position, last_id = number, event_id
        new = (page["epoch"], position, last_id)
        if new != saved:
            # Do not move another worker's cursor backwards. Retrying before a checkpoint is idempotent.
            with dbopen(self.path) as db:
                db.execute("UPDATE standby_cursor SET epoch=?, position=?, last_id=? "
                           "WHERE source=? AND epoch=? AND position=? AND last_id=?", (*new, source, *saved))
        return len(page["rows"])

    def _union(self):
        """Every pending event held by any readable spool, oldest first; each copy is topped up with the rest.

        An ID whose copies hold different bodies is a conflict: it is left in every copy as it is, never sent and
        never copied over the other body (self.conflicts). Raises SpoolError when no spool can be read, so an
        unreadable spool is never reported as "0 waiting"."""
        bodies, order = collections.defaultdict(set), []

        def collect(db):
            for event_id, body in db.execute("SELECT id, body FROM pending ORDER BY rowid"):
                if event_id not in bodies:
                    order.append(event_id)
                bodies[event_id].add(bytes(body))

        read = self._each(collect)
        if not read:
            raise SpoolError("no spool can be read")
        self.unreadable = len(self.spools) - read
        self.conflicts = [i for i in order if len(bodies[i]) > 1]
        clean = [(i, next(iter(bodies[i]))) for i in order if len(bodies[i]) == 1]
        if len(self.spools) > 1:
            self._each(lambda db: db.executemany("INSERT OR IGNORE INTO pending VALUES (?,?)", clean))
        return [body for _, body in clean]

    def spooled(self):
        """Events waiting (conflicts included). Raises SpoolError when no spool can be read."""
        with self.lock:
            return len(self._union()) + len(self.conflicts)

    def drain(self):
        with self.lock:
            rows = [(body,) for body in self._union()]
        # Replay ends the RTO, and one at a time costs a TLS round trip for every event.
        with concurrent.futures.ThreadPoolExecutor(8) as pool:
            return list(pool.map(lambda row: self.deliver(json.loads(row[0])), rows))


if __name__ == "__main__":
    import argparse
    from pathlib import Path

    parser = argparse.ArgumentParser()
    parser.add_argument("config", type=Path)
    parser.add_argument("spool")
    parser.add_argument("--event", type=Path)
    parser.add_argument("--mirror", help="second spool file, on another storage device (overrides the config's mirror)")
    parser.add_argument("--sync-standby", action="store_true",
                        help="continuously copy the standby journal to the primary collectors")
    parser.add_argument("--interval", type=float, default=2.0, help="idle/retry interval in seconds")
    args = parser.parse_args()
    if args.sync_standby and (args.event or not 0.1 <= args.interval <= 3600):
        parser.error("use --sync-standby separately, with --interval between 0.1 and 3600")
    settings = json.loads(args.config.read_text(encoding="utf-8-sig"))
    if args.mirror:
        settings["mirror"] = args.mirror
    # Exit codes: 0 sent, 1 some not sent yet (kept for retry), 3 not kept in every copy, 4 same ID with a
    # different body (refused; the earlier record is kept), 5 no spool can be read (not "0 waiting").
    try:
        sender = Sender(args.spool, **settings)
        if args.sync_standby:
            if not sender.standby_url or not sender.standby_read:
                parser.error("--sync-standby requires a configured standby replication token")
            prior = None
            try:
                while True:
                    try:
                        count = sender.sync_standby_page()
                        state = {"state": "copied" if count else "idle", "records": count}
                    except (OSError, HTTPException, sqlite3.Error, RuntimeError, ValueError, KeyError) as exc:
                        state = {"state": "retry", "error": type(exc).__name__}
                        if isinstance(exc, RuntimeError):
                            state["reason"] = str(exc)
                        count = 0
                    if state != prior or count:
                        print(json.dumps(state), flush=True)
                    prior = state
                    if not count:
                        time.sleep(args.interval)
            except KeyboardInterrupt:
                raise SystemExit(0)
        kept = None
        if args.event:
            kept = sender.enqueue(json.loads(args.event.read_text()))
        results = sender.drain()
        waiting = sender.spooled()
    except SpoolError as error:
        print(json.dumps({"error": "spool unreadable", "detail": str(error)}))
        raise SystemExit(5)
    print(json.dumps({"kept": kept, "delivered": sum(ok for ok, _ in results), "pending": sum(not ok for ok, _ in results),
                      "awaiting_backup_or_retry": waiting, "conflicts": len(sender.conflicts),
                      "unreadable_spools": sender.unreadable, "same_file": sender.same_file,
                      "accepted_by": {("standby" if e == sender.standby_url else str(sender.endpoints.index(e) + 1)): n
                                      for e, n in sender.accepted.items()}}))
    if kept is not None and kept["status"] == "conflict":
        raise SystemExit(4)
    # 3: the event was not kept in every configured spool, so it must not be reported as safely kept.
    if kept is not None and not kept["kept"]:
        raise SystemExit(3)
    raise SystemExit(int(any(not ok for ok, _ in results)))
