"""Exercise the normal sender/standby worker and the existing school dashboard on two devices."""
import argparse
import contextlib
import datetime as dt
import importlib.util
import json
import os
from pathlib import Path
from urllib.parse import urlsplit
import secrets
import socket
import ssl
import sqlite3
import subprocess
import sys
import threading
import time
import zipfile

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "app"))
import service
import sender as production_sender  # load the project's sender before loading earlier capture helpers

sys.path.insert(0, str(ROOT / "tools" / "school"))
import dashboard_bridge
sys.path.insert(0, str(ROOT / "tools" / "home-failover"))
import lab as lan
assert production_sender.__file__ == str(ROOT / "app" / "sender.py")
STATE = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "JY-Return"
CODES = ("baseline", "after", "after_restart")


def check(ok, detail):
    if not ok:
        raise RuntimeError(detail)


def read(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def save(path, value):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(value, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


def previous_reference():
    result = read(ROOT / "evidence/home-failover/RESULT.json")
    stamps = {row["id"]: row["made"] for row in result["events"] if row["ack_lab"] is True}
    check(result["passed"] and len(stamps) == 5
          and sorted(stamps) == sorted(result["lab_db_before_reconnect"]["ids"]),
          "previous evidence disagrees about the five IDs")
    return result["run"], stamps


def original_rows(path):
    session, stamps = previous_reference()
    # Only the private Mac database has the original bodies. Never reconstruct them from the evidence.
    uri = path.resolve().as_uri() + "?mode=ro"
    with contextlib.closing(sqlite3.connect(uri, uri=True)) as db:
        rows = [json.loads(body) for body, in db.execute(
            "SELECT body FROM events WHERE json_extract(CAST(body AS TEXT), '$.session')=?", (session,))]
    check(len(rows) == 5 and all(service.validated(r) for r in rows)
          and {r["id"]: r["at"] for r in rows} == stamps,
          "original Mac database does not match the IDs and timestamps in the previous result")
    return rows


def standby(folder, ip, peer, port=18443, original=None):
    run = "return-" + secrets.token_hex(8)
    folder.mkdir(parents=True, mode=0o700, exist_ok=False)
    lan.certificates(folder, ip)
    cfg = dict(role="store", db=str(folder / "events.db"), write_token=secrets.token_hex(32),
               read_token=secrets.token_hex(32), replication_token=secrets.token_hex(32),
               backup_token=secrets.token_hex(32), heartbeat_timeout=30, cache_ttl=0)
    service.init_db(cfg["db"])
    if original is not None:
        for item in original_rows(original):
            check(service.record(cfg["db"], item)[0] == 201, "archived event could not be staged")
    server = lan.make_server(ip, port, cfg, folder, peer, service.Handler, run, "")
    pair = dict(run=run, original=original is not None, url=f"https://{ip}:{server.server_port}", ca=(folder / "ca.pem").read_text(),
                write_token=cfg["write_token"], replication_token=cfg["replication_token"])
    save(folder / "PAIR-PRIVATE.json", pair)
    return server, pair


def query_school(client_path):
    spec = importlib.util.spec_from_file_location("school_experiment", ROOT / "tools/school-experiment.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    remote = mod.Remote(client_path)
    for field in ("key", "known_hosts"):
        remote.cfg["ssh"][field] = str((client_path.resolve().parent / remote.cfg["ssh"][field]).resolve())
    def query(session):
        # Return only synthetic IDs in this particular session. No other session data leaves the school.
        return json.loads(remote.ssh("store", "sudo", "-n", "python3", "-c", SQL_READ, session))
    return query


SQL_READ = """import sqlite3, json, sys
with sqlite3.connect('file:/var/lib/infra-audit/events.db?mode=ro', uri=True) as db:
    rows = db.execute("SELECT id FROM events WHERE json_extract(CAST(body AS TEXT),'$.session')=? ORDER BY id", (sys.argv[1],)).fetchall()
print(json.dumps([r[0] for r in rows]))"""


@contextlib.contextmanager
def browser_view(client, evidence):
    from playwright.sync_api import sync_playwright
    # The bridge inserts the read-only credential on the server. The page receives only a dummy input.
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    with dashboard_bridge.build(client, "collector-2", port) as server, sync_playwright() as pw:
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            browser = pw.chromium.launch(channel="msedge" if os.name == "nt" else None)
            try:
                page = browser.new_page(viewport={"width": 1050, "height": 660})
                def capture(label):
                    page.goto(f"http://127.0.0.1:{port}/", wait_until="domcontentloaded", timeout=12000)
                    token = page.locator("#token")
                    if not token.is_visible():
                        page.locator("#show-live").click()
                    token.fill("local-readonly")
                    token.locator("xpath=ancestor::form").get_by_role("button").click()
                    page.wait_for_function("() => /^\\d+$/.test(document.querySelector('#count').textContent.trim())", timeout=12000)
                    total = int(page.locator("#count").inner_text())
                    if label in CODES:
                        page.screenshot(path=str(evidence / f"{label}.png"))
                    return total
                yield capture
            finally:
                browser.close()
        finally:
            server.shutdown()
            worker.join()


def primary_probe(client):
    return [lan.tcp_up(client["collectors"][n]) for n in ("collector-1", "collector-2")]


def at_least(deadline, predicate):
    while time.monotonic() < deadline:
        value = predicate()
        if value:
            return value
        time.sleep(.4)
    raise RuntimeError("timed out waiting for independent recovery evidence")


def run(pair, client, folder, query, view, pause=input, scope="windows-vpn-and-mac"):
    run_id = pair["run"]
    check(service.NAME.fullmatch(run_id) and run_id.startswith("return-"), "use a new return-test pair")
    target = urlsplit(pair["url"])
    check(target.scheme == "https" and target.hostname and target.port and not target.username
          and not target.password and not target.query and not target.fragment and not target.path,
          "use the Mac-issued HTTPS pair")
    endpoints = [client["collectors"][key].rstrip("/") for key in ("collector-1", "collector-2")]
    check(len(set(endpoints + [pair["url"]])) == 3, "primary and standby destinations must be distinct")
    priv = folder / "private"
    priv.mkdir(mode=0o700)
    public = folder / "result"
    public.mkdir(exist_ok=True)
    def mark(stage):
        report["stage"] = stage
        report["timeline"].append({"stage": stage, "utc": service.now()})
        save(public / "RESULT.json", report)
    report = dict(scope=scope, run=run_id, passed=False, timeline=[], client_entry="app/sender.py",
                dashboard_scope="existing global counter; exact session IDs verified separately")
    original = pair.get("original") is True
    session, reference = previous_reference() if original else (run_id, {})
    report.update(event_session=session, source="prior Mac SQLite rows" if original else "new sender writes")
    mark("prepare")
    ca = priv / "mac-ca.pem"
    ca.write_text(pair["ca"], encoding="ascii")
    standby_settings = {k: pair[k] for k in ("url", "write_token", "replication_token")}
    standby_settings["ca"] = str(ca)
    # A successful standby write removes the foreground spool item in this experiment.
    # The independent worker has its own empty spool and can obtain the event body only from the Mac.
    settings = dict(endpoints=endpoints, token=client["write_token"], ca=client["ca"], retain=False, standby=standby_settings)
    cfgfile = priv / "sender.json"
    save(cfgfile, settings)
    command = [sys.executable, "-E", "-s", str(ROOT / "app/sender.py"), str(cfgfile)]
    sync_command = command + [str(priv / "sync.db"), "--sync-standby", "--interval", "1"]
    mac_context = ssl.create_default_context(cafile=str(ca))
    def mac_journal():
        status, data = service.request(pair["url"] + "/changes/0", "GET", pair["replication_token"], context=mac_context)
        check(status == 200 and len(data["rows"]) < service.PAGE, "expected a dedicated small standby journal")
        return [json.loads(row[2]) for row in data["rows"]]
    def send(item, wanted):
        eventfile = priv / "event.json"
        save(eventfile, item)
        out = subprocess.run(command + [str(priv / "send.db"), "--event", str(eventfile)], capture_output=True, timeout=35)
        check(out.returncode == 0, "sender CLI could not deliver the synthetic event")
        ack = json.loads(out.stdout)
        check(ack["kept"]["kept"] and ack["delivered"] == 1 and ack["awaiting_backup_or_retry"] == 0
              and (("standby" in ack["accepted_by"]) == wanted), "sender acknowledged unexpected destination or spool state")
    proc = None
    def spawn():
        return subprocess.Popen(sync_command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    def stop(proc):
        if proc is not None and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)
    ids = []
    try:
        pause("[1] Windows 학교 VPN을 끄고, 맥 서버가 준비되면 Enter: ")
        mark("checking_initial_routes")
        check(primary_probe(client) == [False, False], "disconnect the school VPN before the test")
        initial = mac_journal()
        check(len(initial) == len(reference) and {r["id"]: r["at"] for r in initial} == reference,
              "unexpected initial Mac journal")
        pause("[2] 학교 VPN을 연결해 CONNECTED를 확인하고 Enter: ")
        check(all(primary_probe(client)), "both school collectors must be reachable")
        mark("checking_initial_school_data")
        before_ids = query(session)
        report["school_ids_before"] = before_ids
        check(not before_ids, "this session already has school records; the +5 transition cannot be measured again")
        # Send one distinct baseline record, in a different session. Wait out the existing read cache.
        send(lan.new_event(run_id + "-base"), False)
        time.sleep(2.4)
        report["dashboard_before"] = view("baseline")
        mark("school_baseline")
        if not original:
            proc = spawn()
        pause("[3] Wi-Fi는 유지하고 학교 VPN만 끊어 DISCONNECTED 확인 후 Enter: ")
        check(primary_probe(client) == [False, False], "both school ports must be down")
        report["down_before"] = [False, False]
        mark("school_unreachable")
        if original:
            proc = spawn()
            ids = sorted(reference)
        else:
            for _ in range(5):
                ev = lan.new_event(session)
                send(ev, True)
                ids.append(ev["id"])
        rows = mac_journal()
        mac_ids = sorted(r["id"] for r in rows if r["session"] == session)
        check(mac_ids == sorted(ids) and len(set(ids)) == len(rows) == 5, "Mac journal differs from sent IDs")
        check(primary_probe(client) == [False, False] and proc.poll() is None, "outage/recovery worker state changed")
        report.update(ids=ids, mac_ids_before_reconnect=mac_ids, down_after_mac_read=[False, False],
                      foreground_pending_after_ack=None if original else 0)
        mark("five_on_mac")
        print("맥 DB 5/5, 학교 두 곳 접근 불가. 자동 복귀 작업이 이미 실행 중입니다.", flush=True)
        pause("[4] 학교 VPN을 다시 연결하고 CONNECTED 확인 후 Enter. 별도 재전송 명령은 필요 없습니다: ")
        check(all(primary_probe(client)), "school routes must be restored")
        mark("routes_restored")

        def merged():
            check(proc.poll() is None, "recovery worker exited")
            found = query(session)
            return found if sorted(found) == mac_ids else None
        report["school_ids_after_return"] = at_least(time.monotonic() + 90, merged)
        # This existing dashboard has a short cache. The baseline includes the control event.
        time.sleep(2.4)
        report["dashboard_after"] = view("after")
        check(report["dashboard_after"] == report["dashboard_before"] + 5,
              "dashboard delta was not exactly five; isolate concurrent writes and use a new run")
        mark("school_merge_and_dashboard")
        stop(proc)
        proc = None
        # Start a fresh worker state (the original checkpoint is preserved). It rereads all five Mac rows.
        audit_command = sync_command.copy()
        audit_command[audit_command.index(str(priv / "sync.db"))] = str(priv / "fresh-sync.db")
        with (priv / "retry.log").open("wb") as log:
            proc = subprocess.Popen(audit_command, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.DEVNULL)
            def replayed():
                check(proc.poll() is None, "second worker exited")
                lines = (priv / "retry.log").read_text(encoding="utf-8", errors="replace").splitlines()
                return any('"state": "copied"' in line and '"records": 5' in line for line in lines)
            at_least(time.monotonic() + 75, replayed)
        fresh = query(session)
        check(sorted(fresh) == mac_ids, "duplicate-replay verification failed")
        time.sleep(2.4)
        report.update(school_ids_after_repeat=fresh, dashboard_after_repeat=view("after_restart"))
        check(report["dashboard_after_repeat"] == report["dashboard_after"], "dashboard grew after duplicate replay")
        report["dashboard_delta"] = report["dashboard_after"] - report["dashboard_before"]
        report["replay_delta"] = report["dashboard_after_repeat"] - report["dashboard_after"]
        report["missing_ids"] = len(set(ids) - set(fresh))
        report["duplicate_ids"] = len(fresh) - len(set(fresh))
        report["dashboard_method"] = ("existing dashboard in Edge" if scope == "windows-vpn-and-mac"
                                      else "existing dashboard JavaScript in a local DOM harness")
        report["passed"] = True
        mark("complete")
    except BaseException as exc:
        report["failure_type"] = type(exc).__name__
        report["failure_stage"] = report["stage"]
        if type(exc) is RuntimeError:
            report["failure_check"] = str(exc)
        raise
    finally:
        stop(proc)
        save(public / "RESULT.json", report)
        resultzip = folder / "return-results.zip"
        with zipfile.ZipFile(resultzip, "w", zipfile.ZIP_DEFLATED) as z:
            for path in sorted(public.iterdir()):
                if path.name in {"RESULT.json", *(c + ".png" for c in CODES)}:
                    z.write(path, path.name)
        print(("PASS" if report["passed"] else "INCOMPLETE"), resultzip, flush=True)
    return report


def main():
    cmd = argparse.ArgumentParser()
    modes = cmd.add_subparsers(dest="role", required=True)
    m = modes.add_parser("mac")
    m.add_argument("--ip")
    m.add_argument("--peer")
    m.add_argument("--original", action="store_true", help="use the five rows still held in the earlier Mac database")
    m.add_argument("--original-db", type=Path, help="override the location of that earlier Mac database")
    w = modes.add_parser("windows")
    w.add_argument("--pair", type=Path)
    w.add_argument("--school", type=Path, default=lan.default_school())
    args = cmd.parse_args()
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S") + "-" + secrets.token_hex(3)
    if args.role == "mac":
        ip = lan.get_ip(args.ip or input("맥 Wi-Fi IPv4: "))
        peer = lan.get_ip(args.peer or input("Windows Wi-Fi IPv4: "))
        check(ip != peer, "devices must have different LAN addresses")
        dest = STATE / (stamp + "-mac")
        if args.original_db and not args.original:
            cmd.error("--original-db requires --original")
        original = None
        if args.original:
            original = args.original_db or lan.STATE / previous_reference()[0] / "events.db"
            check(original.is_file(), "지난 회차의 맥 events.db가 필요합니다. 새 5건 시험은 --original 없이 시작하세요.")
        server, _ = standby(dest, ip, peer, original=original)
        print("준비 완료. 이 창을 유지하고 새 PAIR 파일만 USB로 전달하세요:", dest / "PAIR-PRIVATE.json", flush=True)
        with server:
            server.serve_forever()
    else:
        if args.pair is None:
            from tkinter import Tk, filedialog
            dialog = Tk()
            dialog.withdraw()
            try:
                name = filedialog.askopenfilename(title="USB에서 이번 회차의 PAIR-PRIVATE.json 선택",
                                                  filetypes=[("페어링 파일", "*.json")])
            finally:
                dialog.destroy()
            if not name:
                cmd.exit(1, "페어링 파일 선택을 취소했습니다.\n")
            args.pair = Path(name)
        pair = read(args.pair)
        client = read(args.school)
        check(client.get("layout", {}).get("stack") == "vpc", "select the final VPC client file")
        client["ca"] = str((args.school.resolve().parent / client["ca"]).resolve())
        dest = STATE / (stamp + "-windows")
        (dest / "result").mkdir(parents=True, mode=0o700)
        with browser_view(client, dest / "result") as view:
            run(pair, client, dest, query_school(args.school), view)


if __name__ == "__main__":
    main()
