"""Exact-value and pattern checks find planted fake secrets in text and OCR, and say how much was checked (2026-12-07).

All values are fake, generated in the test. Nothing reads the operator's real private folder: AUDITLAB_PRIVATE_DIR
and AUDITLAB_HOME point at temporary folders. Outputs must name labels, files and counts, never the values.
Writes evidence/local/32-secret-scan-fake.json when AUDITLAB_WRITE_EVIDENCE=1.
"""
import json
import os
import secrets
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import secret_values  # noqa: E402

NAME = "32222197"
RESULTS = {}


def run(command, env):
    """Run a tool and return (exit code, output text).

    On Windows a piped child prints in the console code page (cp949), and `python -I` ignores PYTHONIOENCODING, so the
    Korean temp path in its output cannot be read as UTF-8 (found on the owner's PC, 2026-12-07). Read bytes and decode
    leniently: every line the tests look for is ASCII."""
    done = subprocess.run(command, capture_output=True, timeout=120, env=env)
    text = lambda b: b.decode("utf-8", "replace") if b else ""
    return done.returncode, text(done.stdout) + text(done.stderr)


class SecretScan(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="auditlab-secret-")
        top = Path(self.temp.name)
        self.base, self.home, self.root = top / "private", top / "home", top / "repo"
        for folder in (self.base / "work" / "pki-vpc", self.home / ".ssh", self.root / "terraform" / "vpc"):
            folder.mkdir(parents=True)
        self.fake = dict(api_key=secrets.token_urlsafe(64), secret_key=secrets.token_urlsafe(64),
                         backup_token=secrets.token_hex(24), write_token=secrets.token_hex(24),
                         ssh_body="AAAAC3NzaC1lZDI1NTE5AAAA" + secrets.token_hex(16), egress="203.0.113.77",
                         public_ip="198.51.100.23")
        self.env = dict(os.environ, AUDITLAB_PRIVATE_DIR=str(self.base), AUDITLAB_HOME=str(self.home))

    def tearDown(self):
        self.temp.cleanup()

    def plant_vpc_only(self):
        """The files a PC has after the final VPC: no school.tfvars, no old pki, no school state."""
        f = self.fake
        (self.base / "secret.tfvars").write_text(f'api_key = "{f["api_key"]}"\nsecret_key = "{f["secret_key"]}"\n')
        (self.base / "work" / "vpc.tfvars").write_text(
            f'admin_cidr = "{f["egress"]}/32"\nssh_public_key = "ssh-ed25519 {f["ssh_body"]} me"\nprefix = "auditlab-vpc"\n')
        (self.base / "work" / "pki-vpc" / "tokens.json").write_text(json.dumps(dict(backup=f["backup_token"], write=f["write_token"], **{role: secrets.token_hex(24) for role in ("read","upstream_read","upstream_write","replication")})))
        (self.home / ".ssh" / "auditlab_ed25519").write_text("-----BEGIN OPENSSH PRIVATE KEY-----\n"
                                                            + secrets.token_urlsafe(48) + "\n-----END OPENSSH PRIVATE KEY-----\n")
        (self.root / "terraform" / "vpc" / "terraform.tfstate").write_text(json.dumps({"resources": [
            {"mode": "managed", "type": "cloudstack_ipaddress", "name": "app",
             "instances": [{"attributes": {"ip_address": f["public_ip"]}}]},
            {"mode": "managed", "type": "cloudstack_instance", "name": "store",
             "instances": [{"attributes": {"ip_address": "172.30.2.10"}}]}]}))

    def test_modes_full_partial_none(self):
        values, sources, mode = secret_values.collect(self.root, self.base, self.home)
        self.assertEqual((mode, values), ("none", {}))
        self.plant_vpc_only()
        values, sources, mode = secret_values.collect(self.root, self.base, self.home)
        self.assertEqual(mode, "full")  # the old school files are not needed for a full VPC check
        self.assertIn("token pki-vpc/backup", values)
        self.assertNotIn("ip vpc store None", values)  # 172.30 is the documented design range
        (self.base / "work" / "pki-vpc" / "tokens.json").unlink()
        (self.root / "terraform" / "vpc" / "terraform.tfstate").write_text("{broken")
        values, sources, mode = secret_values.collect(self.root, self.base, self.home)
        line = secret_values.describe(sources, mode)
        self.assertEqual(mode, "partial")
        self.assertIn("work/pki-vpc/tokens.json", line)
        self.assertIn("terraform/vpc state (unreadable)", line)
        for value in self.fake.values():
            self.assertNotIn(value, line)
        RESULTS["modes"] = dict(empty="none", vpc_only="full", tokens_missing_state_broken=line)

    def test_empty_or_incomplete_core_files_cannot_count_as_full(self):
        self.plant_vpc_only()
        for path, partial in ((self.base / "secret.tfvars", 'api_key = "fake-only"'),
                              (self.base / "work" / "pki-vpc" / "tokens.json", '{"write":"only-one-test-role"}'),
                              (self.root / "terraform" / "vpc" / "terraform.tfstate", '{"resources":[]}'),
                              (self.base / "work" / "vpc.tfvars", 'prefix = "unused"')):
            with self.subTest(path=path.name):
                before = path.read_bytes()
                path.write_text(partial)
                _, sources, mode = secret_values.collect(self.root, self.base, self.home)
                self.assertEqual(mode, "partial")
                self.assertTrue(any(s["status"] == "incomplete" for s in sources))
                path.write_bytes(before)

    def test_private_key_fragments_after_first_line_are_checked(self):
        self.plant_vpc_only()
        fragment = secrets.token_urlsafe(36)
        key = self.home / ".ssh" / "auditlab_ed25519"
        key.write_text(key.read_text().replace("-----END", fragment + "\n-----END"))
        values, _, mode = secret_values.collect(self.root, self.base, self.home)
        self.assertEqual(mode, "full")
        self.assertTrue(secret_values.present(values, fragment.encode()))

    def test_package_verify_finds_planted_values_in_text(self):
        self.plant_vpc_only()
        f = self.fake
        archive = Path(self.temp.name) / "planted.zip"
        with zipfile.ZipFile(archive, "w") as z:
            z.writestr(f"{NAME}/docs/note.md", f"backup token {f['backup_token']}\ncollector at {10}.0.3.7\n")
            z.writestr(f"{NAME}/tools/run.log", f"public {f['public_ip']} via {f['egress']}\n")
            z.writestr(f"{NAME}/README.md", "clean\n")
        code, out = run([sys.executable, "-I", str(ROOT / "tools" / "school" / "package.py"), str(self.root),
                         str(Path(self.temp.name) / "scratch"), "--verify", str(archive)], self.env)
        self.assertEqual(code, 1, out)
        self.assertIn("exact values: full", out)
        self.assertIn("PROBLEM secret value: token pki-vpc/backup 1 ['docs/note.md']", out)
        self.assertIn("PROBLEM secret value: ip vpc app None 1 ['tools/run.log']", out)
        self.assertIn("PROBLEM secret value: vpn egress (vpc) 1 ['tools/run.log']", out)
        self.assertIn("PROBLEM pattern: private IPv4 1 ['docs/note.md']", out)
        for value in f.values():
            self.assertNotIn(value, out)
        RESULTS["text"] = [l for l in out.splitlines() if l.startswith(("exact values", "PROBLEM secret", "PROBLEM pattern"))]

    def test_ocr_private_ranges_and_exemptions(self):
        addresses = [(10, 0, 1, 7), (192, 168, 20, 31), (172, 16, 2, 9),
                     (172, 29, 4, 250), (172, 31, 255, 255), (172, 30, 4, 8),
                     (172, 15, 1, 2), (172, 32, 1, 2), (192, 168, 300, 4)]
        files = [f"sample-{i}.png" for i in range(len(addresses))]
        rows = [dict(file=file, part="image", text=". ".join(map(str, address)))
                for file, address in zip(files, addresses)]
        ocr, summary = Path(self.temp.name) / "ocr.json", Path(self.temp.name) / "summary.json"
        ocr.write_text(json.dumps(rows), encoding="utf-8")
        code, _ = run([sys.executable, "-I", str(ROOT / "tools" / "ocr-findings.py"),
                       str(ocr), str(summary)], self.env)
        self.assertEqual(code, 0)
        hits = json.loads(summary.read_text(encoding="utf-8"))["findings"]["IPv4 not masked"]
        self.assertEqual(hits, [f"{file} (image)" for file in files[:5]])

    def test_ocr_findings_find_tokens_and_split_addresses(self):
        self.plant_vpc_only()
        f = self.fake
        parts = [dict(file="evidence/a.png", part="image", text=f"token: {f['backup_token'][:20]}\n{f['backup_token'][20:]}"),
                 dict(file="evidence/b.gif", part="frame 3/62", text="ssh 10. 0.3.7 port 22"),
                 dict(file="evidence/c.pdf", part="page 4/55", text=f"key {f['ssh_body']}"),
                 dict(file="evidence/d.png", part="image", text="masked x.x.x.x and 172.30.1.5")]
        ocr, summary = Path(self.temp.name) / "ocr.json", Path(self.temp.name) / "summary.json"
        ocr.write_text(json.dumps(parts), encoding="utf-8")
        code, printed = run([sys.executable, "-I", str(ROOT / "tools" / "ocr-findings.py"), str(ocr), str(summary)], self.env)
        report = json.loads(summary.read_text("utf-8"))
        findings = report["findings"]
        # ocr-findings reads the state of this checkout, which has none: partial, and the summary says which is missing.
        self.assertEqual(report["exact_values"], "partial")
        self.assertEqual(report["exact_sources"]["terraform/vpc state"], "absent")
        self.assertEqual(findings["exact secret value: token pki-vpc/backup"], ["evidence/a.png (image)"])  # split by OCR
        self.assertEqual(findings["IPv4 not masked"], ["evidence/b.gif (frame 3/62)"])
        self.assertEqual(findings["exact secret value: ssh public body (vpc)"], ["evidence/c.pdf (page 4/55)"])
        self.assertFalse(any("d.png" in hit for hits in findings.values() for hit in hits))
        for value in f.values():
            self.assertNotIn(value, printed + summary.read_text("utf-8"))
        RESULTS["ocr"] = findings


def tearDownModule():
    if os.environ.get("AUDITLAB_WRITE_EVIDENCE") == "1" and RESULTS:
        (ROOT / "evidence" / "local" / "32-secret-scan-fake.json").write_text(json.dumps(
            {"scope": "local, fake values generated in the test (never the operator's); code of 2026-12-07",
             "results": RESULTS}, ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    unittest.main()
