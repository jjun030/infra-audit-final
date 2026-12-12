"""Run the project dashboard on loopback with local experiments and optional existing school access."""
import argparse
import copy
import http.client
import json
import os
from pathlib import Path
import secrets
import ssl
import sys
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [str(HERE), str(ROOT / "app")]
import scenarios
import service


class Console:
    def __init__(self, data, school=None):
        self.db = data / "console.db"
        self.school = school
        self.token = secrets.token_urlsafe(32)
        self.lock = threading.Lock()
        self.job = None
        data.mkdir(parents=True, mode=0o700, exist_ok=True)
        if school:
            cfg = json.loads(school.read_text(encoding="utf-8-sig"))
            if cfg.get("layout", {}).get("stack") != "vpc":
                raise ValueError("최종 VPC client.json을 선택하세요.")
            self.client = cfg
            self.tls = ssl.create_default_context(cafile=str((school.parent / cfg["ca"]).resolve()))
        else:
            service.init_db(self.db)

    def forward(self, method, event=None):
        if not self.school:
            if method == "GET":
                return 200, service.stats(self.db, 30)
            return service.record(self.db, event)
        read = method == "GET"
        for name in ("collector-2", "collector-1"):
            base = self.client["collectors"][name].rstrip("/")
            try:
                result = service.request(base + ("/summary" if read else "/events"), method,
                                         self.client["read_token" if read else "write_token"], event,
                                         context=self.tls, timeout=3)
                if result[0] < 500:
                    return result
            except (OSError, ValueError, http.client.HTTPException):
                continue
        return 503, {"error": "학교 VPN 및 수집기 연결을 확인하세요."}

    def launch(self, kind):
        with self.lock:
            if self.job and self.job["state"] == "running":
                return 409, {"error": "실행 중인 실험이 있습니다."}
            self.job = {"id": secrets.token_hex(8), "scenario": kind, "state": "running", "started": service.now(),
                        "scope": "isolated-loopback", "timeline": []}
            initial = copy.deepcopy(self.job)
        def note(message):
            with self.lock:
                self.job["timeline"].append({"at": service.now(), "message": message})
        def perform():
            try:
                result = scenarios.run(kind, note)
                with self.lock:
                    self.job.update(result, state="complete")
            except Exception as exc:
                with self.lock:
                    self.job.update(state="error", passed=False, finished=service.now(),
                                    error=f"{type(exc).__name__} · Python, OpenSSL 및 로컬 포트 상태를 확인하세요.")
        threading.Thread(target=perform, daemon=False).start()
        return 202, initial


def server_for(app, port=0):
    class Handler(BaseHTTPRequestHandler):
        def reply(self, status, value, mime="application/json; charset=utf-8"):
            body = value if isinstance(value, bytes) else service.pack(value)
            self.send_response(status)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.end_headers()
            self.wfile.write(body)

        def handle_request(self):
            host = f"127.0.0.1:{self.server.server_port}"
            if self.headers.get("Host") != host:
                return self.reply(403, {"error": "host"})
            if self.command == "GET" and self.path == "/":
                return self.reply(200, (ROOT / "app/dashboard.html").read_bytes(), "text/html; charset=utf-8")
            # All API fetches must come from the local page. The random header is required for mutations.
            if self.headers.get("Sec-Fetch-Site") != "same-origin":
                return self.reply(403, {"error": "same origin required"})
            if self.command == "GET":
                if self.path == "/console/info":
                    return self.reply(200, {"mode": "school" if app.school else "local", "token": app.token})
                if self.path == "/console/job":
                    with app.lock:
                        snapshot = copy.deepcopy(app.job)
                    return self.reply(200, snapshot)
                if self.path == "/summary":
                    return self.reply(*app.forward("GET"))
            if self.command == "POST":
                if (self.headers.get("Origin") != "http://" + host
                    or not secrets.compare_digest(self.headers.get("X-Console-Token", ""), app.token)):
                    return self.reply(403, {"error": "승인된 로컬 콘솔에서 실행하세요."})
                try:
                    length = int(self.headers.get("Content-Length", 0))
                    if not 0 < length <= 2048:
                        return self.reply(413, {"error": "size"})
                    obj = json.loads(self.rfile.read(length))
                except (ValueError, OSError):
                    return self.reply(400, {"error": "입력 형식 오류"})
                if self.path == "/events":
                    if not service.validated(obj) or not obj["session"].startswith("console-"):
                        return self.reply(400, {"error": "합성 세션 필드를 확인하세요."})
                    return self.reply(*app.forward("POST", obj))
                if self.path == "/console/jobs" and isinstance(obj, dict) and isinstance(obj.get("scenario"), str) and obj["scenario"] in scenarios.SCENARIOS:
                    return self.reply(*app.launch(obj["scenario"]))
            return self.reply(404, {"error": "route"})

        def do_GET(self):
            self.handle_request()

        def do_POST(self):
            self.handle_request()

        def log_message(self, *_):
            pass

    return ThreadingHTTPServer(("127.0.0.1", port), Handler)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--school", type=Path, nargs="?", const=Path(os.environ.get("LOCALAPPDATA") or Path.home())
                        / "DKU-InfraAudit/work/pki-vpc/client.json", help="use an existing private school VPC configuration")
    parser.add_argument("--data", type=Path, default=Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "Auditlab-Console")
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()
    data = args.data.resolve()
    school = args.school.resolve() if args.school else None
    os.chdir(ROOT)  # Lab starts the project service by its repository-relative path.
    app = Console(data, school)
    with server_for(app, args.port) as srv:
        addr = f"http://127.0.0.1:{srv.server_port}/"
        print("AUDITLAB", addr, flush=True)
        if not args.no_browser:
            webbrowser.open(addr)
        try:
            srv.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
