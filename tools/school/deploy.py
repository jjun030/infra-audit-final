"""Deploy the app to the two assignment VMs, or rehearse the same configs on loopback.

  python -I deploy.py --rehearsal DIR    # no VM contact
  python -I deploy.py                    # install on the VMs in this module's state

Firewall rules are not touched: the operator runs firewall_rules.py first.
Keys and tokens stay under work/pki (or DIR); nothing secret is printed.
"""
import json
import secrets
import ssl
import subprocess
import sys
import time
import uuid
from pathlib import Path

WORK = Path(__file__).resolve().parent
sys.path.insert(0, str(WORK))
import nodes  # noqa: E402

ROOT = nodes.ROOT
sys.path.insert(0, str(ROOT / "app"))
from service import now, request  # noqa: E402

OPENSSL = r"C:\Program Files\Git\ucrt64\bin\openssl.exe"
PORTS = {"store": 9443, "collector": 8443}


def kind(role):
    return "store" if role == "store" else "collector"


def openssl(*args):
    subprocess.run([OPENSSL, *map(str, args)], check=True, capture_output=True)


def build(ips, out, remote):
    out.mkdir(parents=True, exist_ok=True)
    ca, ca_key = out / "ca.pem", out / "ca.key"
    if not ca.exists():
        openssl("req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:P-256", "-nodes", "-days", "60",
                "-subj", "/CN=auditlab-ca", "-keyout", ca_key, "-out", ca)
    token_file = out / "tokens.json"
    if not token_file.exists():
        token_file.write_text(json.dumps({n: secrets.token_hex(24)
                                          for n in ("read", "write", "upstream_read", "upstream_write")}))
    token = json.loads(token_file.read_text())
    store_url = f"https://{ips['store']}:{PORTS['store']}"
    configs = {}
    for role, ip in ips.items():
        key, csr, cert, ext = (out / f"{role}{s}" for s in (".key", ".csr", ".pem", ".ext"))
        ext.write_text(f"subjectAltName=IP:{ip}\nextendedKeyUsage=serverAuth\n")
        openssl("req", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:P-256", "-nodes",
                "-subj", f"/CN=auditlab-{role}", "-keyout", key, "-out", csr)
        openssl("x509", "-req", "-in", csr, "-CA", ca, "-CAkey", ca_key, "-CAcreateserial", "-days", "60",
                "-extfile", ext, "-out", cert)
        is_store = role == "store"
        cfg = dict(role=kind(role), bind=ip, port=PORTS[kind(role)],
                   db="/var/lib/infra-audit/events.db" if remote else str(out / "events.db"),
                   ca="/etc/infra-audit/ca.pem" if remote else str(ca),
                   cert="/etc/infra-audit/tls.pem" if remote else str(cert),
                   key="@credential" if remote else str(key),
                   heartbeat_timeout=30, cache_ttl=0,
                   read_token=token["upstream_read" if is_store else "read"],
                   write_token=token["upstream_write" if is_store else "write"])
        if not is_store:
            cfg.update(store=store_url, upstream_read=token["upstream_read"], upstream_write=token["upstream_write"])
        configs[role] = out / f"{role}.json"
        configs[role].write_text(json.dumps(cfg))
    client = dict(collectors={r: f"https://{ip}:{PORTS['collector']}" for r, ip in ips.items() if r != "store"},
                  ca=str(ca), write_token=token["write"], read_token=token["read"],
                  ssh=dict(key=str(nodes.KEY), known_hosts=str(nodes.KNOWN_HOSTS), user="ubuntu", hosts=ips))
    (out / "client.json").write_text(json.dumps(client))
    return configs, client


def put(role, data, path, mode):
    nodes.ssh(role, "sudo", "install", "-m", mode, "-o", "root", "-g", "root", "/dev/stdin", path, data=data)


def install(ips, out, configs):
    for role in sorted(ips, reverse=True):  # store first
        nodes.ssh(role, "cloud-init", "status", "--wait", timeout=600, first=True)
        nodes.ssh(role, "sudo", "install", "-d", "-m", "0755", "/opt/infra-audit", "/etc/infra-audit")
        for name in ("service.py", "dashboard.html"):
            put(role, (ROOT / "app" / name).read_bytes(), f"/opt/infra-audit/{name}", "0644")
        put(role, configs[role].read_bytes(), "/etc/infra-audit/config.json", "0600")
        put(role, (out / f"{role}.key").read_bytes(), "/etc/infra-audit/tls.key", "0600")
        put(role, (out / f"{role}.pem").read_bytes(), "/etc/infra-audit/tls.pem", "0644")
        put(role, (out / "ca.pem").read_bytes(), "/etc/infra-audit/ca.pem", "0644")
        unit = (ROOT / "tools" / "infra-audit.service").read_bytes().replace(b"\r\n", b"\n")
        put(role, unit, "/etc/systemd/system/infra-audit.service", "0644")
        nodes.ssh(role, "sudo", "systemctl", "daemon-reload")
        nodes.ssh(role, "sudo", "systemctl", "enable", "infra-audit")
        nodes.ssh(role, "sudo", "systemctl", "restart", "infra-audit")
        print("installed", role)


def verify(client):
    tls = ssl.create_default_context(cafile=client["ca"])
    for role, url in client["collectors"].items():
        for attempt in range(60):
            try:
                if (request(url + "/health", "GET", "", context=tls)[0] == 200
                        and request(url + "/summary", "GET", client["read_token"], context=tls, timeout=4)[0] == 200):  # 200 only once the store answers too
                    break
            except OSError:
                pass
            time.sleep(.5)
        else:
            raise SystemExit(f"{role}: /health did not become ready")
        event = dict(id=uuid.uuid4().hex, session="deploy-check", action="test", result="ok", at=now())
        checks = {
            "health": True,
            "post_201": request(url + "/events", "POST", client["write_token"], event, context=tls)[0] == 201,
            "repeat_is_duplicate": request(url + "/events", "POST", client["write_token"], event, context=tls)[0] == 200,
            "summary_counts_event": request(url + "/summary", "GET", client["read_token"], context=tls)[1].get("events", 0) >= 1,
            "read_token_cannot_write": request(url + "/events", "POST", client["read_token"], event, context=tls)[0] == 403,
            "write_token_cannot_read": request(url + "/summary", "GET", client["write_token"], context=tls)[0] == 403,
        }
        print(role, checks)
        if not all(checks.values()):
            raise SystemExit(1)


def main():
    if sys.argv[1:2] == ["--rehearsal"]:
        out = Path(sys.argv[2])
        PORTS.update(store=29443, collector=28443)  # 8443 is taken by another program on this PC
        configs, client = build({"store": "127.0.0.1", "collector-1": "127.0.0.1"}, out, remote=False)
        procs = [subprocess.Popen([sys.executable, str(ROOT / "app" / "service.py"), str(configs[r])])
                 for r in ("store", "collector-1")]
        try:
            verify(client)
        finally:
            for proc in procs:
                proc.terminate()
                proc.wait(10)
    elif len(sys.argv) == 1:
        ips = nodes.addresses()
        out = WORK / "pki"
        configs, client = build(ips, out, remote=True)
        install(ips, out, configs)
        verify(client)
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    main()
