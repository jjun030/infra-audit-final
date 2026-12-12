"""Deploy the app to the five VPC VMs and optionally restore a journal copy into the primary store.

  python -I deploy_vpc.py --prepare-only          # new build: private CA and tokens in <work>/pki-vpc, nothing else
  python -I deploy_vpc.py --rehearsal             # the same configs on loopback with a write/read check
  python -I deploy_vpc.py                         # new build on the VMs (empty journal)
  python -I deploy_vpc.py --restore FILE.db       # migration: also restore a journal copy into the primary
  add --reuse-old-pki to keep the CA and tokens of an older <work>/pki

Firewall rules are not touched (firewall_vpc.py is the operator's step). Keys and tokens stay in work/pki-vpc.
Order: primary store (with the restored journal) -> replica -> collectors -> backup, then checks.
"""
import json
import secrets
import shutil
import sqlite3
import ssl
import subprocess
import sys
import time
import uuid
from contextlib import closing
from pathlib import Path

work = Path(__file__).resolve().parent
sys.path.insert(0, str(work))
import settings  # noqa: E402

OPENSSL = settings.openssl()
pki, old = work / "pki-vpc", work / "pki"


def openssl(*args):
    subprocess.run([OPENSSL, *map(str, args)], check=True, capture_output=True)


def prepare_pki():
    """A private CA and one token per role (six) for this work folder. A new build creates them; an older work folder may reuse its own."""
    pki.mkdir(exist_ok=True)
    if not (pki / "ca.pem").exists() and "--reuse-old-pki" in sys.argv:
        for name in ("ca.pem", "ca.key", "ca.srl", "tokens.json"):
            if (old / name).exists():
                shutil.copyfile(old / name, pki / name)
    if not (pki / "ca.pem").exists():
        openssl("req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:P-256", "-nodes", "-days", "60",
                "-subj", "/CN=auditlab-vpc-ca", "-addext", "basicConstraints=critical,CA:TRUE",
                "-addext", "keyUsage=critical,keyCertSign,cRLSign",  # Python 3.13+ rejects a CA without keyUsage
                "-keyout", pki / "ca.key", "-out", pki / "ca.pem")
        print("new private CA in", pki, flush=True)
    # One token per internal role (2026-12-06): collectors record and read totals with upstream_write/upstream_read,
    # the stores replicate with replication, and the backup reads and confirms with backup. A tokens.json from an
    # earlier deployment only gains the two new names; existing values are kept.
    names = ("read", "write", "upstream_read", "upstream_write", "replication", "backup")
    saved = json.loads((pki / "tokens.json").read_text()) if (pki / "tokens.json").exists() else {}
    missing = [n for n in names if n not in saved]
    if missing:
        saved.update({n: secrets.token_hex(24) for n in missing})
        (pki / "tokens.json").write_text(json.dumps(saved))
        print("new tokens", missing, "in", pki / "tokens.json", "(values not shown)", flush=True)
    return saved


def leaf(role, sans):
    (pki / f"{role}.ext").write_text(f"subjectAltName={','.join(sans)}\nextendedKeyUsage=serverAuth\n")
    openssl("req", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:P-256", "-nodes", "-subj", f"/CN=auditlab-vpc-{role}",
            "-keyout", pki / f"{role}.key", "-out", pki / f"{role}.csr")
    openssl("x509", "-req", "-in", pki / f"{role}.csr", "-CA", pki / "ca.pem", "-CAkey", pki / "ca.key", "-CAcreateserial",
            "-days", "60", "-extfile", pki / f"{role}.ext", "-out", pki / f"{role}.pem")


def rehearsal(token):
    """The same configs on loopback: primary, replica and one collector, then a write/read check. No VM is touched."""
    import tempfile
    sys.path.insert(0, str(settings_root() / "app"))
    from service import now as stamp, request as call
    leaf("loopback", ["IP:127.0.0.1"])
    ports = dict(store=29443, replica=29444, collector=28443)
    base = dict(bind="127.0.0.1", ca=str(pki / "ca.pem"), cert=str(pki / "loopback.pem"), key=str(pki / "loopback.key"),
                heartbeat_timeout=30, cache_ttl=0)
    with tempfile.TemporaryDirectory(prefix="auditlab-vpc-rehearsal-") as folder:
        stores = [f"https://127.0.0.1:{ports['store']}", f"https://127.0.0.1:{ports['replica']}"]
        roles = dict(read_token=token["upstream_read"], write_token=token["upstream_write"],
                     replication_token=token["replication"], backup_token=token["backup"])
        cfgs = {"store": dict(base, role="store", port=ports["store"], db=f"{folder}/primary.db", peers=[stores[1]], sync_interval=.3,
                              **roles),
                "replica": dict(base, role="store", port=ports["replica"], db=f"{folder}/replica.db", peers=[stores[0]], sync_interval=.3,
                                **roles),
                "collector": dict(base, role="collector", port=ports["collector"], store=stores[0], stores=stores,
                                  read_token=token["read"], write_token=token["write"],
                                  upstream_read=token["upstream_read"], upstream_write=token["upstream_write"])}
        procs = []
        try:
            for name, cfg in cfgs.items():
                path = Path(folder) / f"{name}.json"
                path.write_text(json.dumps(cfg))
                procs.append(subprocess.Popen([sys.executable, str(settings_root() / "app" / "service.py"), str(path)]))
            tls = ssl.create_default_context(cafile=str(pki / "ca.pem"))
            url = f"https://127.0.0.1:{ports['collector']}"
            for _ in range(100):
                try:
                    if call(url + "/summary", "GET", token["read"], context=tls)[0] == 200:
                        break
                except OSError:
                    time.sleep(.1)
            event = dict(id=uuid.uuid4().hex, session="rehearsal", action="test", result="ok", at=stamp())
            checks = {"post_201": call(url + "/events", "POST", token["write"], event, context=tls)[0] == 201,
                      "repeat_200": call(url + "/events", "POST", token["write"], event, context=tls)[0] == 200,
                      "read_200": call(url + "/summary", "GET", token["read"], context=tls)[0] == 200,
                      "read_token_cannot_write": call(url + "/events", "POST", token["read"], event, context=tls)[0] == 403,
                      "totals_token_cannot_read_journal":
                          call(stores[0] + "/changes/0", "GET", token["upstream_read"], context=tls)[0] == 403,
                      "record_token_cannot_confirm_backup":
                          call(stores[0] + "/backup-ack", "POST", token["upstream_write"], {"through": 1, "id": event["id"]},
                               context=tls)[0] == 403}
            time.sleep(2)
            with closing(sqlite3.connect(f"{folder}/replica.db")) as db:
                checks["replica_has_event"] = bool(db.execute("select 1 from events where id=?", (event["id"],)).fetchone())
        finally:
            for proc in procs:
                proc.terminate()
                proc.wait(10)
    print("loopback rehearsal", checks, flush=True)
    raise SystemExit(0 if all(checks.values()) else 1)


def settings_root():
    sys.path.insert(0, str(work))
    from repo_root import ROOT as found
    return found


if "--prepare-only" in sys.argv or "--rehearsal" in sys.argv:
    tokens = prepare_pki()
    if "--rehearsal" in sys.argv:
        rehearsal(tokens)
    raise SystemExit(0)

import nodes  # noqa: E402

if nodes.stack() != "vpc":
    raise SystemExit("the VPC state has no VMs yet: plan with tf_vpc.py and let the operator apply it first")
ROOT = nodes.ROOT
sys.path.insert(0, str(ROOT / "app"))
from service import now, request  # noqa: E402

ips, public = nodes.addresses(), nodes.public_addresses()
STORES = ("store", "replica")
COLLECTORS = {"collector-1": 8443, "collector-2": 8444}
url = lambda role: f"https://{ips[role]}:9443"
DB = "/var/lib/private/infra-audit/events.db"


def put(role, data, path, mode="0644"):
    nodes.ssh(role, "sudo", "install", "-m", mode, "-o", "root", "-g", "root", "/dev/stdin", path,
              data=data.replace(b"\r\n", b"\n") if path.endswith((".py", ".service", ".timer", ".html")) else data,
              timeout=300)


def wait_health(role, port):
    for _ in range(90):
        if nodes.ssh(role, "curl", "-fsS", "--max-time", "3", "--cacert", "/etc/infra-audit/ca.pem",
                     f"https://{ips[role]}:{port}/health", check=False).returncode == 0:
            return
        time.sleep(1)
    raise SystemExit(f"{role}: not healthy")


token = prepare_pki()

configs = {}
for role, ip in ips.items():
    sans = [f"IP:{ip}"] + ([f"IP:{public['app']}"] if role in COLLECTORS else [])
    leaf(role, sans)
    base = dict(bind=ip, ca="/etc/infra-audit/ca.pem", cert="/etc/infra-audit/tls.pem", key="@credential",
                heartbeat_timeout=30, cache_ttl=0)
    if role in STORES:
        other = "replica" if role == "store" else "store"
        cfg = dict(base, role="store", port=9443, db="/var/lib/infra-audit/events.db", peers=[url(other)],
                   read_token=token["upstream_read"], write_token=token["upstream_write"],
                   replication_token=token["replication"], backup_token=token["backup"])
    elif role in COLLECTORS:
        cfg = dict(base, role="collector", port=8443, store=url("store"), stores=[url("store"), url("replica")],
                   read_token=token["read"], write_token=token["write"],
                   upstream_read=token["upstream_read"], upstream_write=token["upstream_write"])
    else:
        cfg = dict(role="backup", ca=base["ca"], stores=[url("store"), url("replica")], backup_token=token["backup"])
    configs[role] = cfg
    (pki / f"{role}.json").write_text(json.dumps(cfg))

import mtu_vpc  # noqa: E402

mtu_vpc.apply()
unit = (ROOT / "tools" / "infra-audit.service").read_bytes()
systemd = ROOT / "tools" / "systemd"
for role in ("store", "replica", "collector-1", "collector-2", "backup"):
    # cloud-init ends in "error" here: only its package refresh fails (no route to the mirror from the VPC).
    nodes.ssh(role, "cloud-init", "status", "--wait", timeout=900, first=True, check=False)
    if "Status: active" not in nodes.ssh(role, "sudo", "ufw", "status").stdout.decode():
        raise SystemExit(f"{role}: cloud-init did not enable the firewall")
    nodes.ssh(role, "sudo", "install", "-d", "-m", "0755", "/opt/infra-audit", "/etc/infra-audit")
    files = ["service.py", "healthcheck.py"] + (["dashboard.html"] if role in COLLECTORS else []) + \
        (["backup.py"] if role == "backup" else [])
    for name in files:
        put(role, (ROOT / "app" / name).read_bytes(), f"/opt/infra-audit/{name}")
    put(role, json.dumps(configs[role]).encode(), "/etc/infra-audit/config.json", "0600")
    put(role, (pki / "ca.pem").read_bytes(), "/etc/infra-audit/ca.pem")
    if role == "backup":
        for suffix in ("service", "timer"):
            put(role, (systemd / f"auditlab-backup.{suffix}").read_bytes(), f"/etc/systemd/system/auditlab-backup.{suffix}")
        nodes.ssh(role, "sudo", "systemctl", "daemon-reload")
        continue
    put(role, (pki / f"{role}.key").read_bytes(), "/etc/infra-audit/tls.key", "0600")
    put(role, (pki / f"{role}.pem").read_bytes(), "/etc/infra-audit/tls.pem")
    put(role, unit, "/etc/systemd/system/infra-audit.service")
    for suffix in ("service", "timer"):
        put(role, (systemd / f"auditlab-health.{suffix}").read_bytes(), f"/etc/systemd/system/auditlab-health.{suffix}")
    nodes.ssh(role, "sudo", "systemctl", "daemon-reload")
    nodes.ssh(role, "sudo", "systemctl", "enable", "infra-audit")
    if role == "store" and "--restore" in sys.argv:
        source = work / sys.argv[sys.argv.index("--restore") + 1]
        with closing(sqlite3.connect(source)) as db:
            rows = db.execute("SELECT count(*) FROM events").fetchone()[0]
        began = time.monotonic()
        nodes.ssh(role, "sudo", "systemctl", "start", "infra-audit")  # creates the state directory
        nodes.ssh(role, "sudo", "systemctl", "stop", "infra-audit")
        nodes.ssh(role, "sudo", "sh", "-c", f"d=$(dirname {DB}); rm -f {DB} {DB}-wal {DB}-shm; cat > {DB}.part && "
                  f"chown --reference=$d {DB}.part && chmod 600 {DB}.part && mv {DB}.part {DB}",
                  data=source.read_bytes(), timeout=600)
        print(f"store: restored {source.name} ({rows} rows) in {time.monotonic() - began:.1f} s", flush=True)
    nodes.ssh(role, "sudo", "systemctl", "restart", "infra-audit")
    wait_health(role, 9443 if role in STORES else 8443)
    nodes.ssh(role, "sudo", "systemctl", "enable", "--now", "auditlab-health.timer")
    print(f"auditlab-vpc-{role}: installed and healthy", flush=True)

nodes.ssh("backup", "sudo", "systemctl", "start", "auditlab-backup.service", timeout=300, check=False)
nodes.ssh("backup", "sudo", "systemctl", "enable", "--now", "auditlab-backup.timer")
print("auditlab-vpc-backup:", nodes.ssh("backup", "sudo", "journalctl", "-u", "auditlab-backup.service", "-n", "5",
                                        "--no-pager", "-o", "cat").stdout.decode().strip().splitlines()[-1:], flush=True)

journals = {"primary": ["store", "/var/lib/infra-audit/events.db"], "replica": ["replica", "/var/lib/infra-audit/events.db"],
            "backup": ["backup", "/var/lib/auditlab-backup/events-mirror.db"]}
client = dict(collectors={role: f"https://{public['app']}:{port}" for role, port in COLLECTORS.items()},
              ca=str(pki / "ca.pem"), write_token=token["write"], read_token=token["read"],
              ssh=dict(key=str(nodes.KEY), known_hosts=str(nodes.KNOWN_HOSTS), user="ubuntu",
                       hosts={role: nodes.endpoint(role)[0] for role in ips},
                       ports={role: nodes.endpoint(role)[1] for role in ips}),
              layout=dict(stack="vpc", prefix="auditlab-vpc", roles=list(ips), private=ips, backup="backup",
                          primary=["store", "infra-audit", "/var/lib/private/infra-audit"],
                          replica=["replica", "infra-audit", "/var/lib/private/infra-audit"], journals=journals))
(pki / "client.json").write_text(json.dumps(client))
(pki / "spool").mkdir(exist_ok=True)

tls = ssl.create_default_context(cafile=client["ca"])
for role, address in client["collectors"].items():
    for _ in range(60):
        try:
            if request(address + "/summary", "GET", client["read_token"], context=tls, timeout=4)[0] == 200:
                break
        except OSError:
            pass
        time.sleep(1)
    else:
        raise SystemExit(f"{role}: not reachable from this PC through port forwarding (check firewall_vpc.py)")
    event = dict(id=uuid.uuid4().hex, session="deploy-check", action="test", result="ok", at=now())
    checks = {
        "post_201": request(address + "/events", "POST", client["write_token"], event, context=tls)[0] == 201,
        "repeat_is_duplicate": request(address + "/events", "POST", client["write_token"], event, context=tls)[0] == 200,
        "read_token_cannot_write": request(address + "/events", "POST", client["read_token"], event, context=tls)[0] == 403,
        "write_token_cannot_read": request(address + "/summary", "GET", client["write_token"], context=tls)[0] == 403,
    }
    print(role, "via port forwarding", checks, flush=True)
    if not all(checks.values()):
        raise SystemExit(1)
