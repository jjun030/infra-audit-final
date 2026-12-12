"""The share gate removes fake secrets from text, logs, a JSON status and a rendered capture (2026-12-09).

All secret values are fake and generated here; AUDITLAB_PRIVATE_DIR and AUDITLAB_HOME point at temporary folders,
so the operator's real files are never read. Assertions look for the fake values themselves in every output.
Writes evidence/local/40-share-safe-fake.json when AUDITLAB_WRITE_EVIDENCE=1.
"""
import hashlib
import json
import os
import secrets
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import share_safe  # noqa: E402

RESULTS = {}


def run(args, env, cwd=None):
    done = subprocess.run([sys.executable, "-I", str(ROOT / "tools" / "share_safe.py"), *args], capture_output=True,
                          timeout=120, env=env, cwd=cwd)
    text = lambda b: b.decode("utf-8", "replace") if b else ""
    return done.returncode, text(done.stdout), text(done.stderr)


class ShareSafe(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="auditlab-share-")
        top = Path(self.temp.name)
        self.base, self.home, self.work = top / "private", top / "home", top / "work"
        for folder in (self.base / "work" / "pki-vpc", self.home / ".ssh", self.work):
            folder.mkdir(parents=True)
        self.fake = dict(api_key=secrets.token_urlsafe(64), secret_key=secrets.token_urlsafe(64),
                         write_token=secrets.token_hex(24), backup_token=secrets.token_hex(24),
                         ssh_body="AAAAC3NzaC1lZDI1NTE5AAAA" + secrets.token_hex(16), egress="203.0.113.77",
                         key_line=secrets.token_urlsafe(48))
        f = self.fake
        (self.base / "secret.tfvars").write_text(f'api_key = "{f["api_key"]}"\nsecret_key = "{f["secret_key"]}"\n')
        (self.base / "work" / "vpc.tfvars").write_text(
            f'admin_cidr = "{f["egress"]}/32"\nssh_public_key = "ssh-ed25519 {f["ssh_body"]} me"\n')
        (self.base / "work" / "pki-vpc" / "tokens.json").write_text(
            json.dumps(dict(write=f["write_token"], backup=f["backup_token"], **{role: secrets.token_hex(24) for role in ("read", "upstream_read", "upstream_write", "replication")})))
        (self.home / ".ssh" / "auditlab_ed25519").write_text(
            "-----BEGIN OPENSSH PRIVATE KEY-----\n" + f["key_line"] + "\n-----END OPENSSH PRIVATE KEY-----\n")
        self.env = dict(os.environ, AUDITLAB_PRIVATE_DIR=str(self.base), AUDITLAB_HOME=str(self.home),
                        PYTHONIOENCODING="utf-8")
        self.normal = ("store healthy role=store\ncollector-1 healthy 8443\nbackup mark 243275\n"
                       "check PASS 48 calls 0 mismatches\nfile sha256 " + "ab" * 32 + "\nreplica 172.30.2.12 ok\n")
        self.mixed = (self.normal + f'api_key = "{f["api_key"]}"\n'
                      f"GET /client/api?command=listVirtualMachines&apikey={f['api_key']}&signature=abc123def456\n"
                      f"Authorization: Bearer {f['write_token']}\n"
                      f"backup token {f['backup_token']}\n"
                      f"ssh-ed25519 {f['ssh_body']} me\n"
                      f"from {f['egress']} port 22\n"
                      "-----BEGIN OPENSSH PRIVATE KEY-----\n" + f["key_line"] + "\n-----END OPENSSH PRIVATE KEY-----\n"
                      f"unknown-key {secrets.token_urlsafe(64)}\n")

    def tearDown(self):
        self.temp.cleanup()

    def assert_clean(self, text, where):
        for name, value in self.fake.items():
            self.assertNotIn(value, text, f"{name} left in {where}")

    def gate(self):
        return share_safe.Gate(root=self.work, base=self.base, home=self.home)

    def test_windows_user_path_is_hidden_without_changing_the_evidence(self):
        original = r"PS C:\Users\가상 사용자\audit> result: 240 IDs"
        gate = self.gate()
        filtered = gate.filter(original)
        self.assertNotIn("가상 사용자", filtered)
        self.assertIn(r"\audit> result: 240 IDs", filtered)
        self.assertEqual(gate.filter(filtered), filtered)
        self.assertTrue(gate.leftover(original))
        self.assertFalse(gate.leftover(filtered))

    def test_normal_input_unchanged(self):
        gate = self.gate()
        self.assertEqual(gate.filter(self.normal), self.normal)
        self.assertEqual(gate.counts, {})
        RESULTS["normal_input_unchanged"] = True

    def test_mixed_input_masked(self):
        gate = self.gate()
        safe = gate.filter(self.mixed)
        self.assert_clean(safe, "filtered text")
        self.assertEqual(gate.leftover(safe), [])
        for line in self.normal.splitlines():
            self.assertIn(line, safe)  # status lines survive
        self.assertIn("[MASKED:", safe)
        self.assertIn("203.0.x.x", safe.replace("[MASKED:vpn egress (vpc)]", "203.0.x.x"))
        RESULTS["mixed_masked"] = dict(sorted(gate.counts.items()))

    def test_pattern_only_without_private_files(self):
        gate = share_safe.Gate(root=self.work, base=self.work / "none", home=self.work / "none")
        self.assertEqual(gate.mode, "none")
        safe = gate.filter(self.mixed)
        self.assert_clean(safe, "pattern-only filtered text")
        RESULTS["pattern_only_masked"] = dict(sorted(gate.counts.items()))

    def test_run_mode_console_and_file(self):
        log = self.work / "child.txt"
        log.write_text(self.mixed, "utf-8")
        out = self.work / "share" / "child.txt"
        code, stdout, stderr = run(["run", "--out", str(out), "--", sys.executable, "-c",
                                    f"import sys;sys.stdout.write(open(r'{log}',encoding='utf-8').read());sys.exit(7)"],
                                   self.env)
        self.assertEqual(code, 7)  # the command's own exit code
        self.assert_clean(stdout + stderr, "run console")
        self.assert_clean(out.read_text("utf-8"), "run share file")
        self.assertIn("exact_values", stderr)
        code, stdout, _ = run(["check", str(out)], self.env)
        self.assertEqual(code, 0, stdout)
        code, stdout, _ = run(["check", str(log)], self.env)
        self.assertEqual(code, 1)
        self.assert_clean(stdout, "check output")
        RESULTS["run_mode"] = dict(exit_passed_through=True, share_file_clean=True, raw_log_flagged=True)

    def test_root_option_reads_the_work_folder_state(self):
        state = self.work / "terraform" / "vpc"
        state.mkdir(parents=True)
        address = "198.51.100.23"
        (state / "terraform.tfstate").write_text(json.dumps({"resources": [{"mode": "managed", "type": "cloudstack_ipaddress",
            "name": "tier", "instances": [{"index_key": "app", "attributes": {"ip_address": address}}]}]}))
        log = self.work / "addr.txt"
        log.write_text(f"connect {address}:8443\n", "utf-8")
        code, stdout, stderr = run(["--root", str(self.work), "filter", str(log)], self.env)
        self.assertEqual(code, 0)
        self.assertNotIn(address, stdout)
        self.assertIn("ip vpc tier app", stderr)  # masked as the exact state value, not only as a shape
        self.assertIn("5 of 8", stderr)
        RESULTS["root_option"] = True

    def test_refused_commands(self):
        cases = [["type", r"%LOCALAPPDATA%\DKU-InfraAudit\secret.tfvars"], ["Get-Content", "work\\pki-vpc\\tokens.json"],
                 ["terraform", "output", "-json"], ["terraform", "state", "pull"], ["cat", "~/.ssh/auditlab_ed25519"],
                 ["python", "cs.py", "getUserKeys"], ["Get-ChildItem", "env:"], ["notepad", "work/pki-vpc/collector.key"]]
        for command in cases:
            self.assertTrue(share_safe.refused(command), command)
            code, stdout, _ = run(["run", "--", *command], self.env)
            self.assertEqual(code, 3, command)
        allowed = [["python", "tools/school/roles_vpc.py", "check"], ["terraform", "plan", "-detailed-exitcode"],
                   ["ssh", "-i", "key.pub.txt"], ["Get-FileHash", "a.zip"], ["cat", "auditlab_ed25519.pub"]]
        for command in allowed:
            self.assertIsNone(share_safe.refused(command), command)
        RESULTS["refused_commands"] = dict(refused=len(cases), allowed=len(allowed))

    def test_capture_stage_refuses_credential_commands(self):
        code = subprocess.run([sys.executable, "-I", str(ROOT / "tools" / "capture-stage.py"), "x", "terraform", "output"],
                              capture_output=True, cwd=self.work, env=self.env, timeout=60)
        self.assertEqual(code.returncode, 3)
        self.assertFalse((self.work / "evidence").exists())  # nothing was captured
        RESULTS["capture_stage_refuses"] = True

    def test_status_allowlist(self):
        status = self.work / "status.json"
        status.write_text(json.dumps({"name": "store", "status": "healthy", "token": self.fake["write_token"],
                                      "checks": [{"name": "backup-ack", "code": 403, "auth": "Bearer " + self.fake["backup_token"]}],
                                      "note": "egress " + self.fake["egress"]}))
        code, stdout, stderr = run(["status", str(status), "--allow", "name,status,checks,code,note"], self.env)
        self.assertEqual(code, 0)
        data = json.loads(stdout)
        self.assertNotIn("token", data)
        self.assertNotIn("auth", data["checks"][0])
        self.assertEqual(data["checks"][0]["code"], 403)
        self.assert_clean(stdout + stderr, "status output")
        RESULTS["status_allowlist"] = dict(kept=sorted(data), dropped_fields=json.loads(stderr.split("share-safe:", 1)[1])["masked"].get("dropped field"))

    def test_real_logs_pass_unchanged(self):
        """Every text log already in evidence/ (status lines, plans, run IDs, hashes) must pass the shape filter
        unchanged when no private file is present: the gate must not hide the evidence it is meant to share."""
        gate = share_safe.Gate(root=self.work, base=self.work / "none", home=self.work / "none")
        files = sorted((ROOT / "evidence").rglob("*.txt"))
        changed = []
        for path in files:
            text = path.read_text("utf-8", "replace")
            if path.name == "SHA256SUMS.txt":
                # A checksum at column zero has no trusted label in generic text. Validate the
                # digest from the file itself and still apply the redactor to its relative path.
                for line in text.splitlines():
                    digest, name = line.split(" *./", 1)
                    item = (path.parent / name).resolve()
                    self.assertIn(path.parent.resolve(), item.parents)
                    self.assertEqual(hashlib.sha256(item.read_bytes()).hexdigest(), digest)
                    self.assertEqual(gate.filter(name), name)
                continue
            if gate.filter(text) != text:
                changed.append(path.relative_to(ROOT).as_posix())
        self.assertGreater(len(files), 200)
        self.assertEqual(changed, [])
        RESULTS["existing_logs_unchanged"] = dict(files=len(files), changed=len(changed))

    @unittest.skipUnless(shutil.which("tesseract") and __import__("importlib.util").util.find_spec("PIL"),
                         "tesseract or Pillow not installed")
    def test_rendered_capture_has_no_fake_value(self):
        from PIL import Image, ImageDraw, ImageFont  # noqa: F401  (Pillow is a lab extra; skipped if absent)
        gate = self.gate()
        safe = gate.filter(self.mixed)
        image = Image.new("RGB", (1800, 30 * (safe.count("\n") + 2)), "white")
        draw = ImageDraw.Draw(image)
        for i, line in enumerate(safe.splitlines()):
            draw.text((10, 10 + 30 * i), line, fill="black")
        png = self.work / "capture.png"
        image.resize((image.width * 2, image.height * 2)).save(png)
        text = subprocess.run(["tesseract", str(png), "-", "-l", "eng"], capture_output=True, timeout=120,
                              env=dict(os.environ, OMP_THREAD_LIMIT="1")).stdout.decode("utf-8", "replace")
        self.assertIn("healthy", text)  # OCR works on this image
        flat = "".join(text.split())
        for name, value in self.fake.items():
            self.assertNotIn(value, flat, f"{name} visible in the rendered capture")
        RESULTS["rendered_capture_ocr_clean"] = True

    @classmethod
    def tearDownClass(cls):
        if os.environ.get("AUDITLAB_WRITE_EVIDENCE") == "1" and RESULTS:
            out = ROOT / "evidence" / "local" / "40-share-safe-fake.json"
            out.write_text(json.dumps(dict(tool="tools/share_safe.py", test="tests/test_share_safe.py",
                                           fake_values=7, note="all values fake; outputs checked for each fake value",
                                           results=RESULTS), ensure_ascii=False, indent=1) + "\n", "utf-8")


if __name__ == "__main__":
    unittest.main()
