"""Short, fixed-size exercises on fresh loopback services. No school credentials or targets."""
import concurrent.futures
import contextlib
import http.client
import importlib.util
import math
from pathlib import Path
import shutil
import sqlite3
import sys
import tempfile
import threading
import time

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "app"), str(ROOT / "tools")]
from experiment import Lab, event, free_port
from sender import Sender
from service import now, request


def module_at(name, rel):
    spec = importlib.util.spec_from_file_location(name, ROOT / rel)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def send(writer, item, first=None):
    if not writer.enqueue(item)["kept"] or not writer.deliver(item, first)[0]:
        raise RuntimeError("합성 이벤트가 승인되지 않았습니다.")


def tally(expected, rows):
    found = set(rows)
    return {"누락": len(set(expected) - found), "예상 밖 ID": len(found - set(expected)),
            "중복": len(rows) - len(found)}


def failover(lab, note):
    writer = lab.sender(["a", "b"], "send.db")
    control = event()
    send(writer, control, 0)
    note("수집기 A의 정상 쓰기 확인")
    lab.stop("a")
    note("격리된 수집기 A 정지")
    items = [event() for _ in range(5)]
    start = time.monotonic()
    first_ms = None
    for item in items:
        send(writer, item, 0)
        if first_ms is None:
            first_ms = round((time.monotonic() - start) * 1000, 1)
        if writer.last_endpoint != lab.urls["b"]:
            raise RuntimeError("수집기 B의 승인을 확인할 수 없습니다.")
    ms = round((time.monotonic() - start) * 1000, 1)
    ids = [i["id"] for i in items]
    during = lab.ids()
    note("A를 복구하기 전에 B가 승인한 5개 ID를 주 저장소에서 대조")
    lab.start("a")
    restored = event()
    direct = lab.sender(["a"], "recovery-check.db")
    send(direct, restored, 0)
    back_on_a = direct.last_endpoint == lab.urls["a"] and restored["id"] in lab.ids()
    note("복구된 A의 직접 쓰기 승인과 저장 ID 대조")
    metrics = tally([control["id"], *ids], during)
    return back_on_a and first_ms <= 2000 and not any(metrics.values()), {
        "장애 중 승인": len(ids), "첫 승인 (ms)": first_ms, "다섯 건 소요 (ms)": ms,
        "A 복구 확인": "예" if back_on_a else "아니오", **metrics}, ids


def surge(lab, note):
    def batch(count):
        order = list(range(count))
        items = {i: event() for i in order if i % 4 == 0}
        start = time.monotonic()
        def single(i, due):
            endpoint = ("a", "b")[(i // 4 if i in items else i) % 2]
            try:
                if i in items:
                    code, data = request(lab.urls[endpoint] + "/events", "POST", lab.tokens["write"],
                                         items[i], context=lab.tls)
                    ok = code in (200, 201) and data.get("id") == items[i]["id"]
                else:
                    ok = lab.summary(endpoint)[0] == 200
            except (OSError, http.client.HTTPException, ValueError):
                ok = False
            return ok, (time.monotonic() - due) * 1000
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            pending = []
            for i in order:
                due = start + i / count
                time.sleep(max(0, due - time.monotonic()))
                pending.append(pool.submit(single, i, due))
            results = [f.result() for f in pending]
        p95 = sorted(ms for _, ms in results)[math.ceil(.95 * count) - 1]
        return sum(ok for ok, _ in results), round(p95, 1), [item["id"] for item in items.values()]
    note("기준 부하를 1초 동안 예약 · 조회 75%, 쓰기 25%")
    ok1, low, ids1 = batch(24)
    note("같은 비율로 10배 부하 예약 · 예정 시각 기준 p95 측정")
    ok2, high, ids2 = batch(240)
    metrics = tally(ids1 + ids2, lab.ids())
    return ok1 == 24 and ok2 >= 238 and high <= 2000 and not any(metrics.values()), {
        "급증 오류율 (%)": round(100*(240-ok2)/240, 2),
        "기준 성공 / 24": ok1, "급증 성공 / 240": ok2, "기준 p95 (ms)": low,
        "급증 p95 (ms)": high, "2초 SLO 충족": "예" if high <= 2000 else "아니오", **metrics}, []


def backup(lab, note):
    writer = Sender(str(lab.work / "retained.db"), [lab.urls["a"], lab.urls["b"]],
                    lab.tokens["write"], str(lab.cert))
    items = [event() for _ in range(6)]
    send(writer, items[0])
    saved = lab.work / "snapshot.db"
    with contextlib.closing(sqlite3.connect(lab.db)) as src, contextlib.closing(sqlite3.connect(saved)) as dest:
        src.backup(dest)
    backup_time = time.monotonic()
    note("대조 이벤트 1건 저장 후 SQLite 스냅샷 생성")
    for item in items[1:]:
        send(writer, item)
    down = time.monotonic()
    lab.stop("store")
    for suffix in ("", "-wal", "-shm"):
        Path(str(lab.db) + suffix).unlink(missing_ok=True)
    shutil.copyfile(saved, lab.db)
    lab.start("store")
    note("임시 저장소 복원 · 스풀 재전송 직전 ID 검산")
    ids = [item["id"] for item in items]
    missing_before = tally(ids, lab.ids())["누락"]
    writer.drain()
    readable = lab.summary("a")[0] == 200
    rto = time.monotonic() - down
    metrics = tally(ids, lab.ids())
    return readable and missing_before == 5 and rto <= 15 and down-backup_time <= 60 and not any(metrics.values()), {
        "복원 직후 누락": missing_before, "RPO (초)": round(down - backup_time, 3),
        "재전송 포함 RTO (초)": round(rto, 3), **metrics}, ids


def primary_outage(lab, note):
    lab.urls["replica"] = f"https://127.0.0.1:{free_port()}"
    for name in ("a", "b", "store"):
        lab.stop(name)
    lab.start("store", peers=[lab.urls["replica"]])
    lab.start("replica", peers=[lab.urls["store"]])
    stores = [lab.urls["store"], lab.urls["replica"]]
    for name in ("a", "b"):
        lab.start(name, stores=stores)
    writer = lab.sender(["a", "b"], "primary-outage.db")
    control = event()
    send(writer, control)
    def replica_ids():
        with contextlib.closing(sqlite3.connect(lab.work / "replica.db")) as db:
            return [row[0] for row in db.execute("SELECT id FROM events")]
    def wait_for(read_ids, expected):
        until = time.monotonic() + 12
        while time.monotonic() < until:
            if not any(tally(expected, read_ids()).values()):
                return
            time.sleep(.1)
        raise RuntimeError("복제 완료 제한 시간 초과")
    wait_for(replica_ids, [control["id"]])
    lab.stop("store")
    note("기준 이벤트 복제 확인 후 주 저장소 정지")
    items = [event() for _ in range(5)]
    for i, item in enumerate(items):
        send(writer, item, i % 2)
    ids = [i["id"] for i in items]
    expected = [control["id"], *ids]
    during = tally(expected, replica_ids())
    in_primary = len(set(ids).intersection(lab.ids()))
    note("주 저장소 정지 중 복제 저장소에서 새 ID 5건 확인")
    lab.start("store", peers=[lab.urls["replica"]])
    wait_for(lab.ids, expected)
    metrics = tally(expected, lab.ids())
    note("주 저장소 복구 후 두 저장소의 ID 집합 대조")
    return not any(during.values()) and in_primary == 0 and not any(metrics.values()), {
        "장애 중 복제본 승인": len(ids)-during["누락"], "복구 전 주 DB 반영": in_primary,
        "복구 후 새 ID": len(set(ids).intersection(lab.ids())), **metrics}, ids


def security(lab, note):
    note("격리 수집기의 읽기·쓰기 권한을 각각 검사")
    base = lab.urls["a"]
    cases = [("토큰 없는 조회", "/summary", "GET", "", None, 403),
             ("쓰기 토큰으로 조회", "/summary", "GET", lab.tokens["write"], None, 403),
             ("조회 토큰으로 쓰기", "/events", "POST", lab.tokens["read"], event(), 403),
             ("조회 토큰으로 조회", "/summary", "GET", lab.tokens["read"], None, 200)]
    metrics = {}
    for label, path, method, token, data, expected in cases:
        status, _ = request(base + path, method, token, data, context=lab.tls)
        metrics[label] = status
    policy = module_at("console_vpc_policy", "tools/plan-policy-vpc.py")
    fixtures = list(policy.fixtures())
    policy_ok = policy.self_test()
    note("Terraform VPC plan 정책을 프로젝트의 허용·거부 예제로 검사")
    metrics.update({"정책 예제 수": len(fixtures), "정책 판정 일치": "예" if policy_ok else "아니오"})
    return policy_ok and not lab.ids() and all(metrics[row[0]] == row[-1] for row in cases), metrics, []


def return_path(lab, note):
    kit = module_at("console_return", "tools/return-test/run.py")
    mac_dir = lab.work / "standby"
    server, pair = kit.standby(mac_dir, "127.0.0.1", "127.0.0.1", 0)
    server_thread = threading.Thread(target=server.serve_forever, daemon=True)
    server_thread.start()
    endpoints = [lab.urls["a"], lab.urls["b"]]
    settings = dict(endpoints=endpoints, token=lab.tokens["write"], ca=str(lab.cert), retain=False,
                    standby={**pair, "ca": str(mac_dir / "ca.pem")})
    writer = Sender(str(lab.work / "sender.db"), **settings)
    sync = Sender(str(lab.work / "journal-position.db"), **settings)
    cancel = threading.Event()
    def copy_when_available():
        while not cancel.is_set():
            try:
                sync.sync_standby_page()
            except (ConnectionError, OSError, RuntimeError):
                pass
            cancel.wait(.15)
    thread = threading.Thread(target=copy_when_available, daemon=True)
    try:
        lab.stop("a")
        lab.stop("b")
        thread.start()
        ids = []
        for _ in range(5):
            item = event()
            send(writer, item)
            ids.append(item["id"])
        with contextlib.closing(sqlite3.connect(mac_dir / "events.db")) as db:
            rows = [row[0] for row in db.execute("SELECT id FROM events")]
        if any(tally(ids, rows).values()) or writer.spooled() or lab.ids():
            raise RuntimeError("주 경로 복구 전 저장 위치가 예상과 다릅니다.")
        note("주 경로 두 곳 단절 · 보조 DB의 ID 5개와 빈 송신 대기열 확인")
        lab.start("a")
        lab.start("b")
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline and any(tally(ids, lab.ids()).values()):
            time.sleep(.15)
        first = len(lab.ids())
        note("주 경로 복구 · 백그라운드 자동 복사 결과 대조")
        repeated = Sender(str(lab.work / "fresh-position.db"), **settings).sync_standby_page()
        metrics = tally(ids, lab.ids())
        return first == repeated == 5 and not any(metrics.values()), {
            "보조 저장": len(rows), "자동 복귀": first, "재전송 추가": len(lab.ids()) - first, **metrics}, ids
    finally:
        cancel.set()
        if thread.ident is not None:
            thread.join(10)
        server.shutdown()
        server.server_close()
        server_thread.join()


SCENARIOS = {"failover": failover, "store": primary_outage, "surge": surge, "backup": backup, "return": return_path, "security": security}


def run(kind, note):
    with tempfile.TemporaryDirectory(prefix="auditlab-console-") as temp:
        lab = Lab(Path(temp))
        try:
            for name in ("store", "a", "b"):
                lab.start(name)
            note("루프백 TLS 수집기 2개와 전용 SQLite 저장소 준비")
            passed, metrics, ids = SCENARIOS[kind](lab, note)
            return {"passed": bool(passed), "metrics": metrics, "ids": ids, "finished": now()}
        finally:
            lab.close()
