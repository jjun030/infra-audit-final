"""tools/school/roles_vpc.py rehearsed locally (added 2026-12-07; fake tokens, loopback TLS, no SSH, no school VM).

ssh() is replaced by a stand-in that maps each VM's /etc and /opt into a temporary folder and runs the remote Python
snippets (PROBE, MARK, MIRROR) and the backup locally against an experiment.Lab store. This checks the script's own
logic: plan is read-only, apply keeps a rollback copy, rollback restores the old bytes, check tells a split-role store
(PASS) from a store still on the shared tokens (FAIL), and no token value reaches the log or the evidence.
It is not a school measurement. Writes evidence/local/35-roles-vpc-rehearsal.json when AUDITLAB_WRITE_EVIDENCE=1.
"""
import contextlib
import copy
import glob
import hashlib
import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "app"), str(ROOT / "tools")]
os.chdir(ROOT)

import backup  # noqa: E402
from experiment import Lab, free_port  # noqa: E402

spec = importlib.util.spec_from_file_location("roles_vpc", ROOT / "tools" / "school" / "roles_vpc.py")
rv = importlib.util.module_from_spec(spec)
spec.loader.exec_module(rv)

FAKE = {n: f"fake-{n}-" + "7" * 20 for n in ("read", "write", "upstream_read", "upstream_write")}
RESULTS = {}


class FakeVPC:
    """Five 'VMs' as folders; the stores answer through one Lab store process (or a legacy one)."""

    def __init__(self, base, store_url=None, cert=None, backup_cfg=None):
        self.base, self.store_url, self.cert, self.backup_cfg = Path(base), store_url, cert, backup_cfg
        self.db, self.mirror_dir, self.journal, self.calls = None, Path(base) / "mirror", "", []

    def path(self, role, remote):
        return self.base / role / remote.lstrip("/")

    def ssh(self, role, *args, data=b"", check=True, timeout=180):
        args = list(args)
        if args[0] == "sudo":
            args = args[1:]
        self.calls.append((role, args[0], args[1] if len(args) > 1 else ""))
        out, code = b"", 0
        if args[0] == "sha256sum":
            target = self.path(role, args[1])
            out = (hashlib.sha256(target.read_bytes()).hexdigest() + "  " + args[1]).encode() if target.exists() else b""
            code = 0 if target.exists() else 1
        elif args[:2] == ["install", "-d"]:
            self.path(role, args[-1]).mkdir(parents=True, exist_ok=True)
        elif args[0] == "install":
            target = self.path(role, args[-1])
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
        elif args[0] == "cp":
            *sources, dest = args[2:]
            for source in sources:
                to = self.path(role, dest)
                to = to / Path(source).name if dest.endswith("/") or to.is_dir() else to
                shutil.copy2(self.path(role, source), to)
        elif args[0] == "sh":
            found = sorted(glob.glob(str(self.path(role, "/etc/infra-audit")) + "/rollback-*"))
            out = "\n".join("/etc/infra-audit/" + Path(f).name for f in found).encode()
        elif args[0] == "systemctl" and args[1:] == ["start", "auditlab-backup.service"]:
            code = self.run_backup()
        elif args[0] in ("systemctl", "curl"):
            pass
        elif args[0] == "journalctl":
            out = self.journal.encode()
        elif args[0] == "python3":
            code_text = args[2].replace("/var/lib/infra-audit/events.db", Path(self.db).as_posix()).replace(
                "/var/lib/auditlab-backup/events-mirror.db", (self.mirror_dir / "events-mirror.db").as_posix())
            if role == "collector-1":
                req = json.loads(data)
                req["ca"] = str(self.cert)
                data = json.dumps(req).encode()
            done = subprocess.run([sys.executable, "-I", "-c", code_text, *args[3:]], input=data, capture_output=True)
            out, code = done.stdout, done.returncode
        else:
            raise AssertionError(f"unexpected remote command {args}")
        if check and code:
            raise SystemExit(f"{role}: exit {code}")
        return subprocess.CompletedProcess(args, code, out, b"")

    def run_backup(self):
        buffer = io.StringIO()
        try:
            with contextlib.redirect_stdout(buffer):
                result = backup.run(self.backup_cfg, self.mirror_dir)
                print(f"backup ok rows_received={result['received']} through={result['through']}")
            code = 0
        except Exception as error:  # the unit would exit non-zero
            buffer.write(f"backup failed {type(error).__name__}\n")
            code = 1
        self.journal += buffer.getvalue()
        return code


class Rehearsal(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="auditlab-rolesvpc-")
        self.base = Path(self.temp.name)
        self.saved = {k: getattr(rv, k) for k in ("ssh", "PKI", "EVIDENCE", "LOG", "PRIVATE", "PUBLIC", "PORT")
                      if hasattr(rv, k)}
        rv.PKI = self.base / "pki-vpc"
        rv.EVIDENCE = self.base / "evidence"
        rv.LOG = []
        rv.PUBLIC = {"app": "203.0.113.10", "data": "203.0.113.11"}
        rv.PRIVATE = {r: "127.0.0.1" for r in rv.ROLES}
        rv.PKI.mkdir()

    def tearDown(self):
        for k, v in self.saved.items():
            setattr(rv, k, v)
        self.temp.cleanup()

    def old_vpc(self):
        """The school VPC as deployed before 2026-12-07: shared tokens, old app files."""
        (rv.PKI / "tokens.json").write_text(json.dumps(FAKE))
        vpc = FakeVPC(self.base / "vm")
        configs = {
            "store": dict(role="store", read_token=FAKE["upstream_read"], write_token=FAKE["upstream_write"], peers=["x"]),
            "replica": dict(role="store", read_token=FAKE["upstream_read"], write_token=FAKE["upstream_write"], peers=["y"]),
            "backup": dict(role="backup", stores=["s", "r"], upstream_read=FAKE["upstream_read"],
                           upstream_write=FAKE["upstream_write"]),
        }
        for role, cfg in configs.items():
            raw = json.dumps(cfg).encode()
            (rv.PKI / f"{role}.json").write_bytes(raw)
            vpc.path(role, "/etc/infra-audit").mkdir(parents=True)
            vpc.path(role, "/etc/infra-audit/config.json").write_bytes(raw)
            vpc.path(role, "/opt/infra-audit").mkdir(parents=True)
            for name in rv.app_files(role):
                vpc.path(role, f"/opt/infra-audit/{name}").write_bytes(b"# old app\n")
        rv.ssh = vpc.ssh
        return vpc

    def leaked(self, tokens):
        text = "\n".join(rv.LOG)
        for f in rv.EVIDENCE.glob("*") if rv.EVIDENCE.exists() else []:
            text += f.read_text("utf-8")
        return [n for n, v in tokens.items() if v in text]

    def test_new_config_moves_only_the_internal_tokens(self):
        token = dict(FAKE, replication="R" * 10, backup="B" * 10)
        store = rv.new_config("store", {"role": "store", "read_token": "a"}, token)
        backup_cfg = rv.new_config("backup", {"role": "backup", "upstream_read": "a", "upstream_write": "b", "ca": "c"}, token)
        self.assertEqual(rv.key_changes({"role": "store", "read_token": "a"}, store),
                         (["backup_token", "replication_token"], [], []))
        self.assertEqual(rv.key_changes({"role": "backup", "upstream_read": "a", "upstream_write": "b", "ca": "c"}, backup_cfg),
                         (["backup_token"], ["upstream_read", "upstream_write"], []))
        self.assertEqual(rv.new_config("collector-1", {"x": 1}, token), {"x": 1})

    def test_plan_is_read_only_and_shows_no_values(self):
        vpc = self.old_vpc()
        before = {p: p.read_bytes() for p in (self.base / "vm").rglob("*") if p.is_file()}
        tokens_before = (rv.PKI / "tokens.json").read_bytes()
        result, drift = rv.plan()
        self.assertEqual(drift, [])
        self.assertEqual({p: p.read_bytes() for p in (self.base / "vm").rglob("*") if p.is_file()}, before)
        self.assertEqual((rv.PKI / "tokens.json").read_bytes(), tokens_before)
        self.assertEqual({c[1] for c in vpc.calls}, {"sha256sum"})
        self.assertEqual(self.leaked(FAKE), [])
        # A VM whose config differs from this PC's copy stops the plan (apply would overwrite unknown settings).
        vpc.path("replica", "/etc/infra-audit/config.json").write_text('{"role": "store", "other": 1}')
        self.assertEqual(rv.plan()[1], ["replica"])
        RESULTS["plan"] = dict(remote_commands=sorted({c[1] for c in vpc.calls}), drift_detected=["replica"],
                               token_values_in_output=0)

    def test_apply_then_rollback_restores_the_old_bytes(self):
        vpc = self.old_vpc()
        before = {p.relative_to(self.base): p.read_bytes() for p in (self.base / "vm").rglob("*") if p.is_file()}
        pki_before = {p.name: p.read_bytes() for p in rv.PKI.iterdir()}
        rv.input = lambda prompt: "yes"
        try:
            rv.apply()
            token = json.loads((rv.PKI / "tokens.json").read_text())
            self.assertEqual(set(token), set(FAKE) | {"replication", "backup"})
            for role in rv.CHANGED:
                cfg = json.loads(vpc.path(role, "/etc/infra-audit/config.json").read_text())
                self.assertEqual(cfg, json.loads((rv.PKI / f"{role}.json").read_text()))
                for name in rv.app_files(role):
                    self.assertEqual(vpc.path(role, f"/opt/infra-audit/{name}").read_bytes(),
                                     (ROOT / "app" / name).read_bytes().replace(b"\r\n", b"\n"))
            self.assertEqual(cfg.get("backup_token"), token["backup"])
            self.assertNotIn("upstream_write", cfg)
            self.assertEqual([c for c in vpc.calls if c[0].startswith("collector")], [])
            self.assertEqual(self.leaked(token), [])
            rv.rollback()
        finally:
            del rv.input
        after = {p.relative_to(self.base): p.read_bytes() for p in (self.base / "vm").rglob("*")
                 if p.is_file() and "rollback-" not in str(p)}
        self.assertEqual(after, before)
        for role in rv.CHANGED:
            self.assertEqual((rv.PKI / f"{role}.json").read_bytes(), pki_before[f"{role}.json"])
        RESULTS["apply_rollback"] = dict(changed_vms=list(rv.CHANGED), collectors_touched=0,
                                         after_rollback_identical_files=len(after), token_values_in_output=0)

    def check_against(self, legacy):
        (self.base / "lab").mkdir()
        lab = Lab(self.base / "lab")
        try:
            (rv.PKI / "tokens.json").write_text(json.dumps(lab.tokens))
            if legacy:
                cfg_path = self.base / "lab" / "legacy-store.json"
                port = free_port()
                cfg = dict(role="store", bind="127.0.0.1", port=port, db=str(lab.db), ca=str(lab.cert), cert=str(lab.cert),
                           key=str(lab.key), heartbeat_timeout=30, cache_ttl=0,
                           read_token=lab.tokens["upstream_read"], write_token=lab.tokens["upstream_write"])
                cfg_path.write_text(json.dumps(cfg))
                lab.procs["store"] = subprocess.Popen([sys.executable, "app/service.py", cfg_path],
                                                      stdout=subprocess.DEVNULL)
                lab.urls["store"] = f"https://127.0.0.1:{port}"
                for _ in range(100):
                    try:
                        if backup.call(lab.urls["store"], "GET", "/health", "", lab.tls)[0] == 200:
                            break
                    except OSError:
                        import time
                        time.sleep(.05)
            else:
                lab.start("store")
            rv.PORT = int(lab.urls["store"].rsplit(":", 1)[1])
            vpc = FakeVPC(self.base / "vm", lab.urls["store"], lab.cert,
                          dict(ca=str(lab.cert), stores=[lab.urls["store"]], backup_token=lab.tokens["backup"]))
            vpc.db = lab.db
            rv.ssh = vpc.ssh
            passed = rv.check()
            report = json.loads(next(rv.EVIDENCE.glob("*-check.json")).read_text())
            self.assertEqual(self.leaked(lab.tokens), [])
            return passed, report
        finally:
            lab.close()

    def test_check_passes_on_split_roles(self):
        passed, report = self.check_against(legacy=False)
        self.assertTrue(passed)
        self.assertEqual(report["problems"], [])
        self.assertEqual(len(report["matrix"]), 48)
        self.assertEqual(report["collector_token_backup_ack"], [403, 403])
        backup_acks = [r["status"] for r in report["matrix"] if r["token"] == "backup" and r["route"] == "backup-ack"]
        self.assertEqual(backup_acks, [409, 409])  # accepted role, claim for no row: watermark not moved
        self.assertTrue(all(v["confirmed_through_probe"] for v in report["backup_run"]["per_store"].values()))
        RESULTS["check_split_roles"] = dict(result=report["result"], calls=len(report["matrix"]),
                                            problems=report["problems"], test_events=report["test_events"],
                                            collector_token_backup_ack=report["collector_token_backup_ack"],
                                            backup_token_bogus_claim=backup_acks, backup_run=report["backup_run"])

    def test_check_fails_on_shared_tokens(self):
        passed, report = self.check_against(legacy=True)
        self.assertFalse(passed)
        self.assertEqual(report["collector_token_backup_ack"], [409, 409])  # the deduction: shared token can confirm
        self.assertGreater(len(report["problems"]), 0)
        RESULTS["check_shared_tokens"] = dict(result=report["result"], problems=len(report["problems"]),
                                              collector_token_backup_ack=report["collector_token_backup_ack"],
                                              backup_run_exit=report["backup_run"]["exit"])


SCHOOL = ROOT / "evidence" / "school" / "vpc-roles" / "20261207T085104Z-check.json"
REJUDGE = {}


class SchoolRecord(unittest.TestCase):
    """The exact-status judge on the 2026-12-07 school record (read only; the file itself is never written)."""

    def setUp(self):
        self.raw = SCHOOL.read_bytes()
        self.record = rv.record_from_school_20261207(json.loads(self.raw))

    def tearDown(self):
        self.assertEqual(SCHOOL.read_bytes(), self.raw)  # the school log stays as it was

    def verdict(self, name, record):
        passed, problems = rv.evaluate(record)
        REJUDGE[name] = dict(result="PASS" if passed else "FAIL", problems=problems)
        return passed, problems

    def test_school_record_passes(self):
        passed, problems = self.verdict("school record 20261207T085104Z as saved", self.record)
        self.assertTrue(passed, problems)
        keys = {(r["store"], r["token"], r["route"]) for r in self.record["matrix"]}
        self.assertEqual(len(keys), 48)
        self.assertEqual(sorted(self.record["test_events"]), ["role-check-20261207t085104z-replica-upstream-write",
                                                               "role-check-20261207t085104z-store-upstream-write"])

    def test_a_500_fails(self):
        record = copy.deepcopy(self.record)
        row = next(r for r in record["matrix"] if (r["store"], r["token"], r["route"]) == ("store", "upstream_write", "events"))
        row["status"] = 500
        passed, problems = self.verdict("one 500 (store/upstream_write/events)", record)
        self.assertFalse(passed)
        self.assertIn("store/upstream_write/events: 500, expected 201", problems)

    def test_a_missing_combination_fails(self):
        record = copy.deepcopy(self.record)
        record["matrix"] = [r for r in record["matrix"]
                            if (r["store"], r["token"], r["route"]) != ("replica", "backup", "backup-ack")]
        passed, problems = self.verdict("one combination left out (replica/backup/backup-ack)", record)
        self.assertFalse(passed)
        self.assertIn("missing replica/backup/backup-ack", problems)

    def test_a_repeated_row_does_not_stand_in_for_a_missing_one(self):
        record = copy.deepcopy(self.record)
        record["matrix"] = record["matrix"][:-1] + [record["matrix"][0]]
        passed, problems = self.verdict("last combination replaced by a repeat of the first", record)
        self.assertFalse(passed)
        self.assertTrue(any(p.startswith("repeated") for p in problems) and any(p.startswith("missing") for p in problems))

    def test_missing_replication_fails(self):
        record = copy.deepcopy(self.record)
        event_id = "role-check-20261207t085104z-store-upstream-write"
        record["test_events"][event_id]["replica"] = False
        passed, problems = self.verdict("test event not on the replica", record)
        self.assertFalse(passed)
        self.assertIn(f"test event {event_id} not on replica", problems)

    def test_collector_token_accepted_fails(self):
        record = copy.deepcopy(self.record)
        for r in record["matrix"]:
            if r["token"] == "upstream_write" and r["route"] == "backup-ack":
                r["status"] = 409
        passed, problems = self.verdict("collector token accepted on /backup-ack (409, the old shared setup)", record)
        self.assertFalse(passed)


def tearDownModule():
    if os.environ.get("AUDITLAB_WRITE_EVIDENCE") == "1" and len(REJUDGE) == 6:
        (ROOT / "evidence" / "local" / "37-roles-check-rejudge.json").write_text(json.dumps(dict(
            what="the 2026-12-07 school check record judged again with the exact-status judge (roles_vpc.evaluate), "
                 "then with one change each; the school file is read only and unchanged",
            source=str(SCHOOL.relative_to(ROOT)).replace("\\", "/"),
            source_sha256=hashlib.sha256(SCHOOL.read_bytes()).hexdigest(),
            test_events_from="the saved counts (written 2, on both stores 2, in backup copy 2); that run saved no ID list",
            cases=REJUDGE), indent=1, ensure_ascii=False), encoding="utf-8")
    if os.environ.get("AUDITLAB_WRITE_EVIDENCE") == "1" and len(RESULTS) == 4:
        (ROOT / "evidence" / "local" / "35-roles-vpc-rehearsal.json").write_text(json.dumps(dict(
            what="tools/school/roles_vpc.py rehearsed locally: fake tokens, loopback TLS, ssh replaced by local folders",
            not_a_school_measurement=True, results=RESULTS), indent=1, default=str), encoding="utf-8")


if __name__ == "__main__":
    unittest.main()
