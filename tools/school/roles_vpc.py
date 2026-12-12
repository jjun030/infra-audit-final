r"""Apply the per-role internal tokens to the EXISTING auditlab-vpc (app and config only), measure, or roll back.

  python -I roles_vpc.py plan        # read-only: what would change on which VM (default)
  python -I roles_vpc.py apply       # asks for "yes"; keeps a rollback copy on each changed VM
  python -I roles_vpc.py check       # role matrix measured inside the VPC + one normal backup run
  python -I roles_vpc.py rollback    # asks for "yes"; restores the copies kept by apply

Added 2026-12-07. What it changes, and nothing else:
  store, replica   /opt/infra-audit/service.py (role routes) and /etc/infra-audit/config.json (+ replication_token,
                   backup_token), then a restart of infra-audit, one store at a time
  backup           /opt/infra-audit/backup.py, service.py (the library backup.py imports) and config.json
                   (backup_token instead of the collectors' two tokens), then one backup run
  this PC          work/pki-vpc/tokens.json gains "replication" and "backup"; work/pki-vpc/{role}.json follow
Collectors, certificates, firewall rules, Terraform resources and the journals are not touched; no VM is created or
deleted. Token values are never printed or written to evidence; the evidence holds names, status codes and counts.

Paths: the app files come from the repository that holds this script; the VM addresses from the Terraform state of the
repository named in <work>/repo-root.txt (or --state); keys, tokens and known_hosts from <work>
(%LOCALAPPDATA%\DKU-InfraAudit\work, or --work). Evidence goes to <this repository>/evidence/school/vpc-roles/.
"""
import datetime as dt
import hashlib
import json
import os
import re
import secrets
import shlex
import subprocess
import sys
import time
import uuid
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
ROLES = {"collector-1": ("app", 2201), "collector-2": ("app", 2202), "store": ("data", 2203),
         "replica": ("data", 2204), "backup": ("data", 2205)}
CHANGED = ("store", "replica", "backup")
TOKENS = ("read", "write", "upstream_read", "upstream_write", "replication", "backup")
ROUTES = ("events", "summary", "changes", "backup-ack")
STORES = ("store", "replica")
# Exact status per token and route (2026-12-07 tightened: any answer but 403 used to count as "allowed").
# 201 a recorded event, 200 a normal read, 403 refused, and 409 only for the backup token confirming a row that
# does not exist (the probe's claim matches no row, so an accepted backup role is answered 409, never 200).
EXPECTED = {
    "upstream_write": {"events": 201, "summary": 403, "changes": 403, "backup-ack": 403},
    "upstream_read": {"events": 403, "summary": 200, "changes": 403, "backup-ack": 403},
    "replication": {"events": 403, "summary": 403, "changes": 200, "backup-ack": 403},
    "backup": {"events": 403, "summary": 403, "changes": 200, "backup-ack": 409},
    "write": {"events": 403, "summary": 403, "changes": 403, "backup-ack": 403},
    "read": {"events": 403, "summary": 403, "changes": 403, "backup-ack": 403},
}
COMBOS = len(STORES) * len(EXPECTED) * len(ROUTES)  # 48
PORT = 9443  # both stores listen here inside the VPC
STAMP = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def option(name, default):
    return Path(sys.argv[sys.argv.index(name) + 1]) if name in sys.argv else default


WORK = option("--work", Path(os.environ.get("LOCALAPPDATA", "/nonexistent")) / "DKU-InfraAudit" / "work")
PKI = WORK / "pki-vpc"
KEY = Path.home() / ".ssh" / "auditlab_ed25519"
EVIDENCE = REPO / "evidence" / "school" / "vpc-roles"
LOG = []


def state_path():
    if "--state" in sys.argv:
        return option("--state", None)
    pointer = WORK / "repo-root.txt"
    if not pointer.exists():
        raise SystemExit(f"no {pointer}: pass --state <infra-audit>\\terraform\\vpc\\terraform.tfstate")
    return Path(pointer.read_text("utf-8-sig").strip()) / "terraform" / "vpc" / "terraform.tfstate"


def mask(text):
    return re.sub(r"\b(\d{1,3}\.\d{1,3})\.\d{1,3}\.\d{1,3}\b", lambda m: m.group(0) if m.group(0).startswith("172.30.")
                  else m.group(1) + ".x.x", text)


def say(line=""):
    line = mask(str(line))
    LOG.append(line)
    print(line, flush=True)


def addresses(state):
    private, public = {}, {}
    for resource in state["resources"]:
        if resource["mode"] != "managed":
            continue
        for item in resource["instances"]:
            if resource["type"] == "cloudstack_instance" and item["attributes"]["name"] == f"auditlab-vpc-{item['index_key']}":
                private[item["index_key"]] = item["attributes"]["ip_address"]
            if resource["type"] == "cloudstack_ipaddress":
                public[item["index_key"]] = item["attributes"]["ip_address"]
    if set(private) != set(ROLES):
        raise SystemExit("the VPC state does not hold the five auditlab-vpc VMs; nothing was changed")
    return private, public


def ssh(role, *args, data=b"", check=True, timeout=180):
    tier, port = ROLES[role]
    command = ["ssh", "-i", str(KEY), "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes", "-o", "ConnectTimeout=10",
               "-o", "StrictHostKeyChecking=yes", "-o", f"UserKnownHostsFile={WORK / 'known_hosts.vpc'}",
               "-p", str(port), f"ubuntu@{PUBLIC[tier]}", shlex.join(args)]
    done = subprocess.run(command, input=data, capture_output=True, timeout=timeout)
    if check and done.returncode:
        raise SystemExit(f"{role}: exit {done.returncode}: {mask(done.stderr.decode('utf-8', 'replace'))[-600:]}")
    return done


def put(role, data, path, mode):
    if path.endswith(".py"):
        data = data.replace(b"\r\n", b"\n")
    ssh(role, "sudo", "install", "-m", mode, "-o", "root", "-g", "root", "/dev/stdin", path, data=data)


def new_config(role, old, token):
    """The role's config with the split tokens. Pure, so tests can check it with fake values."""
    cfg = dict(old)
    if role in ("store", "replica"):
        cfg.update(replication_token=token["replication"], backup_token=token["backup"])
    elif role == "backup":
        for name in ("upstream_read", "upstream_write"):
            cfg.pop(name, None)
        cfg["backup_token"] = token["backup"]
    return cfg


def key_changes(old, new):
    added = sorted(set(new) - set(old))
    removed = sorted(set(old) - set(new))
    changed = sorted(k for k in set(old) & set(new) if old[k] != new[k])
    return added, removed, changed


def remote_sha(role, path):
    out = ssh(role, "sudo", "sha256sum", path, check=False).stdout.decode().split()
    return out[0] if out else None


def app_files(role):
    # backup.py imports sync_from from service.py, so the backup VM gets both (it runs no infra-audit service).
    return ["service.py", "backup.py"] if role == "backup" else ["service.py"]


def local_sha(name):
    return hashlib.sha256((REPO / "app" / name).read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def health(role, port=9443, tries=90):
    for _ in range(tries):
        if ssh(role, "curl", "-fsS", "--max-time", "3", "--cacert", "/etc/infra-audit/ca.pem",
               f"https://{PRIVATE[role]}:{port}/health", check=False).returncode == 0:
            return True
        time.sleep(1)
    return False


def load_tokens(write=False):
    path = PKI / "tokens.json"
    saved = json.loads(path.read_text())
    missing = [n for n in ("replication", "backup") if n not in saved]
    if write and missing:
        (PKI / f"tokens.json.bak-{STAMP}").write_text(json.dumps(saved))
        saved.update({n: secrets.token_hex(24) for n in missing})
        path.write_text(json.dumps(saved))
        say(f"this PC: added tokens {missing} to work/pki-vpc/tokens.json (values not shown); "
            f"old file kept as tokens.json.bak-{STAMP}")
    return saved, missing


def plan():
    """Read-only. Returns {role: (old cfg, new cfg)}; stops if a VM's config differs from the copy on this PC."""
    saved, missing = load_tokens()
    preview = dict(saved, **{n: "<new>" for n in missing})
    say(f"plan {STAMP}: tokens on this PC {sorted(saved)}; to add {missing or 'none'}")
    result, drift = {}, []
    for role in CHANGED:
        old = json.loads((PKI / f"{role}.json").read_text())
        local = hashlib.sha256((PKI / f"{role}.json").read_bytes()).hexdigest()
        remote = remote_sha(role, "/etc/infra-audit/config.json")
        new = new_config(role, old, preview)
        added, removed, changed = key_changes(old, new)
        say(f"  auditlab-vpc-{role}: config.json on VM matches work/pki-vpc/{role}.json: {remote == local}")
        say(f"    config keys: add {added or '-'}, remove {removed or '-'}, change {changed or '-'} (values not shown)")
        for name in app_files(role):
            same = remote_sha(role, f"/opt/infra-audit/{name}") == local_sha(name)
            say(f"    /opt/infra-audit/{name}: {'unchanged' if same else 'replace with this repository version'}")
        say(f"    then: {'systemctl restart infra-audit, wait for /health' if role != 'backup' else 'one backup run, timer back on'}")
        drift += [role] if remote != local else []
        result[role] = (old, new)
    say("  collector-1, collector-2: not touched (they use upstream_read/upstream_write, which keep working)")
    say("  not touched anywhere: certificates, ufw, Terraform, journals, VM count")
    if drift:
        say(f"STOP: config on {drift} differs from the copy on this PC; apply would overwrite unknown settings")
    return result, drift


def apply():
    result, drift = plan()
    if drift:
        raise SystemExit(1)
    if input("type yes to apply exactly this: ").strip().lower() != "yes":
        raise SystemExit("cancelled, nothing changed")
    token, _ = load_tokens(write=True)
    keep = f"/etc/infra-audit/rollback-{STAMP}"
    for role in CHANGED:
        ssh(role, "sudo", "install", "-d", "-m", "0700", keep)
        ssh(role, "sudo", "cp", "-p", "/etc/infra-audit/config.json", *[f"/opt/infra-audit/{n}" for n in app_files(role)],
            keep + "/")
        (PKI / f"{role}.json.bak-{STAMP}").write_bytes((PKI / f"{role}.json").read_bytes())
        say(f"auditlab-vpc-{role}: rollback copy in {keep} (config.json, {', '.join(app_files(role))})")
    ssh("backup", "sudo", "systemctl", "stop", "auditlab-backup.timer")
    say("auditlab-vpc-backup: backup timer stopped for the change")
    for role in ("store", "replica"):
        cfg = new_config(role, result[role][0], token)
        put(role, (REPO / "app" / "service.py").read_bytes(), "/opt/infra-audit/service.py", "0644")
        put(role, json.dumps(cfg).encode(), "/etc/infra-audit/config.json", "0600")
        ssh(role, "sudo", "systemctl", "restart", "infra-audit")
        ok = health(role)
        say(f"auditlab-vpc-{role}: service.py and config replaced, restarted, healthy {ok}")
        if not ok:
            raise SystemExit(f"{role} not healthy: run 'python -I roles_vpc.py rollback'")
        (PKI / f"{role}.json").write_text(json.dumps(cfg))
    cfg = new_config("backup", result["backup"][0], token)
    for name in app_files("backup"):
        put("backup", (REPO / "app" / name).read_bytes(), f"/opt/infra-audit/{name}", "0644")
    put("backup", json.dumps(cfg).encode(), "/etc/infra-audit/config.json", "0600")
    run = ssh("backup", "sudo", "systemctl", "start", "auditlab-backup.service", check=False, timeout=300)
    ssh("backup", "sudo", "systemctl", "enable", "--now", "auditlab-backup.timer")
    (PKI / "backup.json").write_text(json.dumps(cfg))
    say(f"auditlab-vpc-backup: service.py, backup.py and config replaced, one run exit {run.returncode}, timer on")
    say(f"next: python -I roles_vpc.py check   (rollback: python -I roles_vpc.py rollback --stamp {STAMP})")


def rollback():
    stamp = sys.argv[sys.argv.index("--stamp") + 1] if "--stamp" in sys.argv else None
    found = {}
    for role in CHANGED:
        names = ssh(role, "sudo", "sh", "-c", "ls -d /etc/infra-audit/rollback-* 2>/dev/null", check=False).stdout.decode().split()
        names = [n for n in names if stamp is None or n.endswith(stamp)]
        if not names:
            raise SystemExit(f"{role}: no rollback copy{' for ' + stamp if stamp else ''}; nothing was changed")
        found[role] = sorted(names)[-1]
        say(f"auditlab-vpc-{role}: restore {found[role]}")
    if input("type yes to restore exactly these: ").strip().lower() != "yes":
        raise SystemExit("cancelled, nothing changed")
    ssh("backup", "sudo", "systemctl", "stop", "auditlab-backup.timer")
    for role in ("store", "replica"):
        ssh(role, "sudo", "cp", "-p", f"{found[role]}/service.py", "/opt/infra-audit/service.py")
        ssh(role, "sudo", "cp", "-p", f"{found[role]}/config.json", "/etc/infra-audit/config.json")
        ssh(role, "sudo", "systemctl", "restart", "infra-audit")
        say(f"auditlab-vpc-{role}: restored and restarted, healthy {health(role)}")
    for name in app_files("backup"):
        ssh("backup", "sudo", "cp", "-p", f"{found['backup']}/{name}", f"/opt/infra-audit/{name}")
    ssh("backup", "sudo", "cp", "-p", f"{found['backup']}/config.json", "/etc/infra-audit/config.json")
    run = ssh("backup", "sudo", "systemctl", "start", "auditlab-backup.service", check=False, timeout=300)
    ssh("backup", "sudo", "systemctl", "enable", "--now", "auditlab-backup.timer")
    say(f"auditlab-vpc-backup: restored, one run exit {run.returncode}, timer on")
    suffix = found["store"].rsplit("rollback-", 1)[1]
    for role in CHANGED:
        copy = PKI / f"{role}.json.bak-{suffix}"
        if copy.exists():
            (PKI / f"{role}.json").write_bytes(copy.read_bytes())
    say("this PC: work/pki-vpc/{role}.json restored; the two extra tokens in tokens.json are unused by the old configs")


# Runs on collector-1 (allowed to reach both stores on 9443). Tokens arrive on stdin and are never written or printed.
PROBE = r'''
import http.client, json, ssl, sys
req = json.load(sys.stdin)
ctx = ssl.create_default_context(cafile=req["ca"])
def call(base, method, path, token, body=None):
    host, port = base.split("//")[1].split(":")
    conn = http.client.HTTPSConnection(host, int(port), timeout=8, context=ctx)
    try:
        conn.request(method, path, body=None if body is None else json.dumps(body, sort_keys=True, separators=(",", ":")),
                     headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"})
        response = conn.getresponse(); response.read(); return response.status
    finally:
        conn.close()
out = {}
for store, base in req["stores"].items():
    for role, token in req["tokens"].items():
        event = dict(req["event"], id=req["event"]["id"] + "-" + store + "-" + role.replace("_", "-"))
        out[store + "|" + role] = {
            "events": call(base, "POST", "/events", token, event),
            "summary": call(base, "GET", "/summary", token),
            "changes": call(base, "GET", "/changes/0", token),
            # a claim that matches no row: a 403 means "not this role", anything else means the role is accepted
            # and the watermark does not move (409); the real confirmation is measured by the backup run below.
            "backup-ack": call(base, "POST", "/backup-ack", token, {"through": 1, "id": "role-check-no-such-row"})}
print(json.dumps(out))
'''

MARK = r'''
import json, sqlite3, sys
db = sqlite3.connect("file:/var/lib/infra-audit/events.db?mode=ro", uri=True)
mark = db.execute("select through from backup_mark").fetchone()
rows = {i: r for i, r in db.execute("select id, rowid from events where id like ?", (sys.argv[1] + "%",))}
print(json.dumps({"mark": mark[0] if mark else 0, "rows": rows}))
'''

MIRROR = r'''
import json, sqlite3, sys
db = sqlite3.connect("file:/var/lib/auditlab-backup/events-mirror.db?mode=ro", uri=True)
print(json.dumps(sorted(r[0] for r in db.execute("select id from events where id like ?", (sys.argv[1] + "%",)))))
'''


def judge(rows):
    """Compare measured rows [{store, token, route, status}] with EXPECTED, exactly.

    Every one of the 48 store/token/route combinations must appear exactly once with exactly the expected status.
    Returns (rows with expected/ok, problems): problems lists each mismatch, missing, repeated or unknown combination."""
    seen, out, problems = {}, [], []
    for r in rows:
        key = (r["store"], r["token"], r["route"])
        if key in seen:
            problems.append(f"repeated {'/'.join(key)}")
            continue
        seen[key] = r["status"]
        if r["store"] not in STORES or r["token"] not in EXPECTED or r["route"] not in ROUTES:
            problems.append(f"unknown {'/'.join(key)}")
    for store in STORES:
        for token in EXPECTED:
            for route in ROUTES:
                want, got = EXPECTED[token][route], seen.get((store, token, route))
                if got is None:
                    problems.append(f"missing {store}/{token}/{route}")
                    continue
                ok = got == want
                out.append(dict(store=store, token=token, route=route, status=got, expected=want, ok=ok))
                if not ok:
                    problems.append(f"{store}/{token}/{route}: {got}, expected {want}")
    return out, problems


def rows_from_probe(statuses):
    """The probe's {"store|token": {route: status}} as rows."""
    return [dict(store=k.split("|")[0], token=k.split("|")[1], route=route, status=status)
            for k, routes in sorted(statuses.items()) for route, status in routes.items()]


def expected_event_ids(prefix):
    """Only the collector record token may write, so the check leaves one event per store."""
    return [f"{prefix}-{store}-upstream-write" for store in STORES]


def evaluate(record):
    """PASS/FAIL of one check record, from the record alone (so a saved record can be judged again).

    record: matrix (rows), test_events {id: {"store", "replica", "backup": bool}}, backup_run {exit, log_has_403,
    per_store {store: {confirmed_through_probe}}}. Returns (passed, problems)."""
    _, problems = judge(record["matrix"])
    events = record.get("test_events") or {}
    if len(events) != len(STORES):
        problems.append(f"test events: {len(events)}, expected {len(STORES)}")
    for event_id, where in sorted(events.items()):
        for place in ("store", "replica", "backup"):
            if not where.get(place):
                problems.append(f"test event {event_id} not on {place}")
    run = record.get("backup_run") or {}
    if run.get("exit") != 0:
        problems.append(f"backup run exit {run.get('exit')}")
    if run.get("log_has_403") is not False:
        problems.append("backup log has 403 (or was not read)")
    for store in STORES:
        if not (run.get("per_store") or {}).get(store, {}).get("confirmed_through_probe"):
            problems.append(f"backup watermark on {store} does not cover the test events")
    return not problems, problems


def record_from_school_20261207(record):
    """The 2026-12-07 school record (written before test_events existed) in the current form, for judging again.

    That run checked the two test events by set intersection and saved only counts: check_events_written,
    on_both_stores (store and replica) and in_backup_copy. Its event IDs follow from its timestamp. Nothing is
    inferred beyond those counts: a count short of 2 marks the place as missing for both events."""
    if "test_events" in record:
        return record
    run = record["backup_run"]
    ids = expected_event_ids(f"role-check-{record['measured_utc'].lower()}")
    complete = run.get("check_events_written") == len(ids)
    both = complete and run.get("on_both_stores") == len(ids)
    backup = complete and run.get("in_backup_copy") == len(ids)
    return dict(record, test_events={i: dict(store=both, replica=both, backup=backup) for i in ids},
                test_events_note="derived from the saved counts (written 2, on both stores 2, in backup copy 2)")


def check():
    token, missing = load_tokens()
    if missing:
        raise SystemExit(f"tokens {missing} do not exist yet: run apply first")
    prefix = f"role-check-{STAMP.lower()}"
    event = dict(id=prefix, session="role-check", action="policy_check", result="ok",
                 at=dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"))
    stores = {s: f"https://{PRIVATE[s]}:{PORT}" for s in ("store", "replica")}
    say(f"check {STAMP}: from auditlab-vpc-collector-1 to both stores, 6 tokens x 4 routes (tokens not shown)")
    before = {s: json.loads(ssh(s, "sudo", "python3", "-c", MARK, prefix).stdout)["mark"] for s in stores}
    raw = ssh("collector-1", "python3", "-c", PROBE, data=json.dumps(dict(
        ca="/etc/infra-audit/ca.pem", stores=stores, tokens={n: token[n] for n in TOKENS}, event=event)).encode()).stdout
    measured = rows_from_probe(json.loads(raw))
    rows, matrix_problems = judge(measured)
    for r in rows:
        say(f"  {r['store']:7} {r['token']:14} {r['route']:10} -> {r['status']}  expect {r['expected']}"
            f"{'' if r['ok'] else '  MISMATCH'}")
    say(f"matrix: {len(measured)} calls, {len(rows)} of {COMBOS} combinations present, problems {len(matrix_problems)}")
    collector_ack = [r for r in rows if r["token"] == "upstream_write" and r["route"] == "backup-ack"]
    say(f"collector record token on /backup-ack: {[r['status'] for r in collector_ack]} (expect 403)")

    # Wait until replication has copied this check's events to both stores, so the backup run below sees them all.
    for _ in range(60):
        held = {s: set(json.loads(ssh(s, "sudo", "python3", "-c", MARK, prefix).stdout)["rows"]) for s in stores}
        if held["store"] == held["replica"] and held["store"]:
            break
        time.sleep(1)
    say(f"check events on store {len(held['store'])}, on replica {len(held['replica'])} before the backup run")

    # Normal backup procedure: the events the probe just wrote must be backed up and confirmed with the backup token.
    started = int(time.time())
    run = ssh("backup", "sudo", "systemctl", "start", "auditlab-backup.service", check=False, timeout=300)
    journal = ssh("backup", "sudo", "journalctl", "-u", "auditlab-backup.service", "--since", f"@{started - 1}",
                  "--no-pager", "-o", "cat", check=False).stdout.decode("utf-8", "replace")
    after = {s: json.loads(ssh(s, "sudo", "python3", "-c", MARK, prefix).stdout) for s in stores}
    mirror = json.loads(ssh("backup", "sudo", "python3", "-c", MIRROR, prefix).stdout)
    backup = {}
    for s in stores:
        written = after[s]["rows"]
        newest = max(written.values()) if written else None
        backup[s] = dict(mark_before=before[s], mark_after=after[s]["mark"], probe_rows_on_this_store=len(written),
                         confirmed_through_probe=newest is not None and after[s]["mark"] >= newest)
        say(f"backup run on {s}: watermark {before[s]} -> {after[s]['mark']}, covers this check's newest row: "
            f"{backup[s]['confirmed_through_probe']}")
    ids = expected_event_ids(prefix)
    test_events = {i: dict(store=i in after["store"]["rows"], replica=i in after["replica"]["rows"], backup=i in mirror)
                   for i in ids}
    unexpected = sorted((set(after["store"]["rows"]) | set(after["replica"]["rows"]) | set(mirror)) - set(ids))
    for i, where in test_events.items():
        say(f"test event {i}: store {where['store']}, replica {where['replica']}, backup copy {where['backup']}")
    say(f"backup service exit {run.returncode}; '403' in its log: {'403' in journal}; other check IDs found: {len(unexpected)}")
    record = dict(
        measured_utc=STAMP, where="school VPC: probe on auditlab-vpc-collector-1, backup run on auditlab-vpc-backup",
        tokens="names only; values never printed or stored", judged="exact status per combination, all 48 required",
        matrix=[dict(r, expected=EXPECTED.get(r["token"], {}).get(r["route"]),
                     ok=r["status"] == EXPECTED.get(r["token"], {}).get(r["route"])) for r in measured],
        test_events=test_events, unexpected_check_ids=unexpected,
        collector_token_backup_ack=[r["status"] for r in collector_ack],
        backup_run=dict(exit=run.returncode, log_has_403="403" in journal, per_store=backup))
    passed, problems = evaluate(record)
    if unexpected:
        passed, problems = False, problems + [f"unexpected check IDs: {len(unexpected)}"]
    for problem in problems:
        say(f"  PROBLEM {problem}")
    say(f"RESULT {'PASS' if passed else 'FAIL'}")
    record.update(problems=problems, result="PASS" if passed else "FAIL")
    EVIDENCE.mkdir(parents=True, exist_ok=True)
    (EVIDENCE / f"{STAMP}-check.json").write_text(json.dumps(record, indent=1), encoding="utf-8")
    return passed


def main():
    global STATE, PRIVATE, PUBLIC
    mode = next((a for a in sys.argv[1:] if a in ("plan", "apply", "check", "rollback")), "plan")
    STATE = state_path()
    PRIVATE, PUBLIC = addresses(json.loads(STATE.read_text()))
    say(f"repository (app files): {REPO.name}; work: {WORK}; state: {STATE}")
    try:
        if mode == "plan":
            raise SystemExit(1 if plan()[1] else 0)
        if mode == "apply":
            apply()
        if mode == "rollback":
            rollback()
        if mode == "check":
            raise SystemExit(0 if check() else 1)
    finally:
        EVIDENCE.mkdir(parents=True, exist_ok=True)
        (EVIDENCE / f"{STAMP}-{mode}.txt").write_text("\n".join(LOG) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
