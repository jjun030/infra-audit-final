"""Bounded-schema audit collector and durable store. Only metadata enters the journal."""
import argparse
import contextlib
import datetime as dt
import hashlib
import hmac
import http.client
import json
import re
import sqlite3
import ssl
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

FIELDS = {"id", "session", "action", "result", "at"}
NAME = re.compile(r"^[a-zA-Z0-9_-]{1,80}$")
ACTIONS = {"test", "read_fixture", "heartbeat", "policy_check"}
RESULTS = {"ok", "denied", "failed"}
PAGE = 2000


def now():
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="milliseconds")


def pack(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()


def validated(event):
    if not isinstance(event, dict) or set(event) != FIELDS:
        return False
    if not all(isinstance(v, str) for v in event.values()):
        return False
    if not all(NAME.fullmatch(event[k]) for k in ("id", "session")):
        return False
    try:
        stamp = dt.datetime.fromisoformat(event["at"])
        if stamp.tzinfo is None or not (946684800 <= stamp.timestamp() <= time.time() + 5):
            return False
    except (ValueError, OverflowError, OSError):
        return False
    return event["action"] in ACTIONS and event["result"] in RESULTS


@contextlib.contextmanager
def dbopen(path):
    db = sqlite3.connect(path, timeout=5)
    try:
        with db:
            yield db
    finally:
        db.close()


def init_db(path):
    with dbopen(path) as db:
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("CREATE TABLE IF NOT EXISTS backup_mark(one INTEGER PRIMARY KEY CHECK(one=1), through INTEGER NOT NULL)")
        db.execute("CREATE TABLE IF NOT EXISTS events(id TEXT PRIMARY KEY, body BLOB NOT NULL, received REAL NOT NULL, heartbeat REAL, denied INTEGER NOT NULL)")
        db.execute("CREATE TABLE IF NOT EXISTS identity(one INTEGER PRIMARY KEY CHECK(one=1), value TEXT NOT NULL)")
        db.execute("INSERT OR IGNORE INTO identity VALUES (1, lower(hex(randomblob(8))))")
        db.execute("CREATE TABLE IF NOT EXISTS peer_cursor(peer TEXT PRIMARY KEY, epoch TEXT, position INTEGER, id TEXT)")
        db.execute("CREATE TABLE IF NOT EXISTS totals(one INTEGER PRIMARY KEY CHECK(one=1), events INTEGER NOT NULL, denied INTEGER NOT NULL, heartbeat REAL)")
        # Reading the totals row keeps /summary O(1); counting the journal made every read a full scan.
        db.execute("""CREATE TRIGGER IF NOT EXISTS totals_insert AFTER INSERT ON events BEGIN
            UPDATE totals SET events = events + 1, denied = denied + NEW.denied,
                heartbeat = max(coalesce(heartbeat, NEW.heartbeat), coalesce(NEW.heartbeat, heartbeat));
        END""")
        # Rebuilt at start, so a journal restored from any older copy has correct totals.
        db.execute("INSERT OR REPLACE INTO totals SELECT 1, count(*), coalesce(sum(denied),0), max(heartbeat) FROM events")


def record(path, event):
    if not validated(event):
        return 400, {"error": "schema"}
    body = pack(event)
    heartbeat = dt.datetime.fromisoformat(event["at"]).timestamp() if event["action"] == "heartbeat" else None
    with dbopen(path) as db:
        added = db.execute("INSERT OR IGNORE INTO events VALUES (?,?,?,?,?)",
                           (event["id"], body, time.time(), heartbeat, int(event["result"] == "denied"))).rowcount
        if added:
            return 201, {"id": event["id"], "accepted": True, "backed": False}
        prior, position = db.execute("SELECT body, rowid FROM events WHERE id=?", (event["id"],)).fetchone()
        mark = db.execute("SELECT through FROM backup_mark").fetchone()
    if prior != body:
        return 409, {"error": "id conflict"}
    return 200, {"id": event["id"], "duplicate": True, "backed": bool(mark and position <= mark[0])}


def changes(path, after):
    """One page of the journal after a row position, with enough identity to notice a replaced journal."""
    with dbopen(path) as db:
        epoch = db.execute("SELECT value FROM identity").fetchone()[0]
        previous = db.execute("SELECT id FROM events WHERE rowid=?", (after,)).fetchone()
        mark = db.execute("SELECT through FROM backup_mark").fetchone()
        rows = db.execute("SELECT rowid, id, body, received FROM events WHERE rowid>? ORDER BY rowid LIMIT ?",
                          (after, PAGE)).fetchall()
    return {"epoch": epoch, "previous": previous[0] if previous else "", "marked": mark[0] if mark else 0,
            "rows": [[n, i, bytes(body).decode(), received] for n, i, body, received in rows]}


def sync_from(path, peer, read_token, write_token, context, acknowledge=True):
    """Pull what this journal lacks from a peer. The backup also tells the peer how far it holds the journal.

    Returns (last row position of the peer held here, rows received, whether anything changed).
    """
    with dbopen(path) as db:
        saved = db.execute("SELECT epoch, position, id FROM peer_cursor WHERE peer=?", (peer,)).fetchone()
    epoch, position, last = saved or (None, 0, "")
    received, changed = 0, saved is None
    while True:
        status, page = request(f"{peer}/changes/{position}", "GET", read_token, timeout=10, context=context)
        if status != 200:
            raise ValueError(f"changes HTTP {status}")
        if epoch is not None and (page["epoch"] != epoch or page["previous"] != last):
            epoch, position, last, changed = None, 0, "", True  # the peer's journal was replaced: start again
            continue
        epoch = page["epoch"]
        rows = page["rows"]
        if rows or changed:
            with dbopen(path) as db:
                for number, event_id, body, stamp in rows:
                    event = json.loads(body)
                    beat = dt.datetime.fromisoformat(event["at"]).timestamp() if event["action"] == "heartbeat" else None
                    db.execute("INSERT OR IGNORE INTO events VALUES (?,?,?,?,?)",
                               (event_id, body.encode(), stamp, beat, int(event["result"] == "denied")))
                    position, last = number, event_id
                db.execute("INSERT OR REPLACE INTO peer_cursor VALUES (?,?,?,?)", (peer, epoch, position, last))
            received += len(rows)
            changed = True
        if len(rows) < PAGE:
            break
        time.sleep(.05)  # leave the write lock to client writes while a whole journal is copied
    # Only the backup acknowledges, after the local commit above. Were replication to acknowledge, losing both
    # stores would lose whatever senders had dropped since the last backup.
    if acknowledge and position and page["marked"] < position:
        status, _ = request(peer + "/backup-ack", "POST", write_token, {"through": position, "id": last},
                            timeout=5, context=context)
        if status != 200:
            raise ValueError(f"acknowledgement HTTP {status}")
        changed = True
    return position, received, changed


def replicate(cfg, context):
    failed = set()
    while True:
        for peer in cfg["peers"]:
            try:
                # Replication only reads; it never confirms a backup, so it holds no token that could.
                sync_from(cfg["db"], peer, cfg.get("replication_token", cfg["read_token"]), None, context,
                          acknowledge=False)
                if peer in failed:
                    failed.discard(peer)
                    print("replication recovered", flush=True)
            except (OSError, ValueError, KeyError, sqlite3.Error, http.client.HTTPException) as error:
                if peer not in failed:
                    failed.add(peer)
                    print("ALERT replication", type(error).__name__, flush=True)
        time.sleep(cfg.get("sync_interval", 1))


def confirm_backup(path, claim):
    """Advance the watermark only if that row still holds that event (it may not, after a restore)."""
    if not isinstance(claim, dict) or type(claim.get("through")) is not int or not isinstance(claim.get("id"), str):
        return 400, {"error": "schema"}
    with dbopen(path) as db:
        if not db.execute("SELECT 1 FROM events WHERE rowid=? AND id=?", (claim["through"], claim["id"])).fetchone():
            return 409, {"error": "backup does not match journal"}
        db.execute("INSERT INTO backup_mark VALUES (1,?) ON CONFLICT(one) DO UPDATE SET through=max(through, excluded.through)",
                   (claim["through"],))
    return 200, {"backed": True}


def stats(path, heartbeat_timeout):
    with dbopen(path) as db:
        count, alerts, beat = db.execute("SELECT events, denied, heartbeat FROM totals").fetchone()
    observed = beat is not None and time.time() - beat <= heartbeat_timeout
    return {"events": count, "alerts": alerts, "observation": "active" if observed else "unknown",
            "sampled_at": now()}


def request(url, method, token, payload=None, ca=None, timeout=2, context=None):
    target = urlsplit(url)
    if target.scheme != "https":
        raise ValueError("HTTPS endpoint required")
    conn = http.client.HTTPSConnection(target.hostname, target.port, timeout=timeout,
                                       context=context or ssl.create_default_context(cafile=ca))
    try:
        conn.request(method, target.path or "/", body=pack(payload) if payload is not None else None,
                     headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"})
        response = conn.getresponse()
        data = response.read()
        return response.status, json.loads(data)
    finally:
        conn.close()


def allowed_tokens(cfg, route):
    """Which credentials may use a route. Each internal role holds only what its job needs.

    collector -> store : write_token   POST /events      (record an event)
                         read_token    GET  /summary     (totals only, never journal rows)
    replica   -> store : replication_token  GET /changes (incremental journal read)
    backup    -> store : backup_token  GET /changes and POST /backup-ack (read, then confirm what it holds)

    A store config written before roles were split (no replication_token/backup_token) keeps working with the old
    shared read/write tokens, and says so at start-up; see legacy_roles().
    """
    if route == "events":
        return [cfg["write_token"]]
    if route == "summary":
        return [cfg["read_token"]]
    if legacy_roles(cfg):
        return [cfg["read_token"] if route == "changes" else cfg["write_token"]]
    if route == "changes":
        return [cfg["replication_token"], cfg["backup_token"]]
    if route == "backup-ack":
        return [cfg["backup_token"]]
    return []


def legacy_roles(cfg):
    return cfg["role"] == "store" and not ("replication_token" in cfg and "backup_token" in cfg)


class Service(ThreadingHTTPServer):
    request_queue_size = 128
    daemon_threads = True

    def process_request_thread(self, conn, addr):
        try:
            conn.settimeout(5)
            conn = self.tls.wrap_socket(conn, server_side=True)
        except OSError:
            conn.close()
            return
        super().process_request_thread(conn, addr)


class Handler(BaseHTTPRequestHandler):
    def send_body(self, status, data, content_type="application/json; charset=utf-8"):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        try:
            self.wfile.write(data)
        except OSError:
            pass

    def dispatch(self, path, mode, event=None):
        cfg = self.server.cfg
        if mode == "write" and not validated(event):
            return 400, {"error": "schema"}
        if cfg["role"] == "store":
            return record(cfg["db"], event) if mode == "write" else (200, stats(cfg["db"], cfg["heartbeat_timeout"]))
        if mode == "read" and cfg["cache_ttl"] > 0:
            with self.server.cache_lock:
                prior = self.server.cached
                if prior and prior[0] > time.monotonic():
                    return 200, dict(prior[1], cache="hit")
        status, data = self.upstream(path, mode, event)
        if mode == "read" and status == 200:
            with self.server.cache_lock:
                self.server.cached = (time.monotonic() + cfg["cache_ttl"], data)
            return status, dict(data, cache="miss")
        return status, data

    def upstream(self, path, mode, event):
        """Try the stores in order, stepping over one that failed several times in a row for a few seconds."""
        cfg, health = self.server.cfg, self.server.store_health
        stores = cfg.get("stores") or [cfg["store"]]
        moment = time.monotonic()
        order = sorted(stores, key=lambda url: health.get(url, (0, 0))[1] > moment)
        for number, url in enumerate(order):
            # With an alternative left, give up early enough to answer inside the sender's 1 s limit.
            limit = .6 if number < len(order) - 1 else 2
            try:
                status, data = request(url + path, "POST" if mode == "write" else "GET", cfg["upstream_" + mode],
                                       event, timeout=limit, context=self.server.client_tls)
            except (OSError, http.client.HTTPException, ValueError):
                status, data = 503, None
            if status < 500:
                health.pop(url, None)
                return status, data
            failures = health.get(url, (0, 0))[0] + 1
            health[url] = (failures, time.monotonic() + 3 if failures >= 3 else 0)
        return 503, {"error": "store unavailable", "observation": "unknown"}

    def run(self, method):
        if method == "GET" and self.path == "/health":
            return self.send_body(200, pack({"process": "up"}))
        if method == "GET" and self.path == "/" and self.server.cfg["role"] != "store":
            return self.send_body(200, Path(__file__).with_name("dashboard.html").read_bytes(),
                                  "text/html; charset=utf-8")
        routes = {("POST", "/events"): "write", ("GET", "/summary"): "read"}
        if self.server.cfg["role"] == "store":
            routes.update({("POST", "/backup-ack"): "write"})
            if re.fullmatch(r"/changes/[0-9]{1,15}", self.path):
                routes["GET", self.path] = "read"
        mode = routes.get((method, self.path))
        if not mode:
            return self.send_body(404, pack({"error": "route"}))
        route = "changes" if self.path.startswith("/changes/") else self.path.strip("/")
        supplied = self.headers.get("Authorization", "").encode()
        # Compare against every allowed token so the time taken does not reveal which one matched.
        matches = [hmac.compare_digest(supplied, ("Bearer " + token).encode())
                   for token in allowed_tokens(self.server.cfg, route)]
        if not any(matches):
            return self.send_body(403, pack({"error": "forbidden"}))
        event = None
        if method == "POST":
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if not 0 < length <= 2048:
                    return self.send_body(413, pack({"error": "size"}))
                event = json.loads(self.rfile.read(length))
            except (ValueError, UnicodeError):
                return self.send_body(400, pack({"error": "json"}))
        try:
            if self.path.startswith("/changes/"):
                return self.send_body(200, pack(changes(self.server.cfg["db"], int(self.path.rsplit("/", 1)[1]))))
            if self.path == "/backup-ack":
                status, obj = confirm_backup(self.server.cfg["db"], event)
            else:
                status, obj = self.dispatch(self.path, mode, event)
        except sqlite3.Error:
            status, obj = 503, {"error": "storage unavailable", "observation": "unknown"}
        self.send_body(status, pack(obj))

    def do_GET(self):
        self.run("GET")

    def do_POST(self):
        self.run("POST")

    def log_message(self, *_):
        pass


def serve(cfg):
    if cfg["role"] == "store":
        init_db(cfg["db"])
        if legacy_roles(cfg):
            print("WARN legacy store config: /changes uses read_token and /backup-ack uses write_token; "
                  "add replication_token and backup_token to separate the roles", flush=True)
    server = Service((cfg["bind"], cfg["port"]), Handler)
    server.cfg = cfg
    server.tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server.tls.minimum_version = ssl.TLSVersion.TLSv1_2
    server.tls.load_cert_chain(cfg["cert"], cfg["key"])
    server.client_tls = ssl.create_default_context(cafile=cfg["ca"])
    server.cache_lock = threading.Lock()
    server.cached = None
    server.store_health = {}
    if cfg["role"] == "store" and cfg.get("peers"):
        threading.Thread(target=replicate, args=(cfg, server.client_tls), daemon=True).start()
    server.serve_forever()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("config", type=Path)
    config = parser.parse_args().config
    settings = json.loads(config.read_text())
    if settings["key"] == "@credential":
        settings["key"] = str(config.with_name("tls.key"))
    serve(settings)


