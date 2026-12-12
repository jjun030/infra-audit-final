"""Exercise the operator's plan/saved commands using local fixtures, without cloud access."""
import contextlib
import io
import json
import os
import runpy
import shutil
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
POLICY = runpy.run_path(str(ROOT / "tools/plan-policy-vpc.py"))


class SavedReview(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name)
        self.script = self.work / "tf_vpc.py"
        shutil.copyfile(ROOT / "tools/school/tf_vpc.py", self.script)
        self.repo = self.work / "repo"
        for path in ["terraform/vpc/.terraform", "evidence/school", "tools"]:
            (self.repo / path).mkdir(parents=True)
        shutil.copyfile(ROOT / "tools/plan-policy-vpc.py", self.repo / "tools/plan-policy-vpc.py")
        self.data = POLICY["compliant"]()
        self.bad_show = False
        self.settings = types.SimpleNamespace(tool=lambda *args: "fake-terraform",
            secret=lambda: dict(api_key="sampleApiValue", secret_key="sampleSecretValue"),
            vpc_vars=lambda: dict(ssh_public_key="samplePubValue", admin_cidr="192.0.2.7/32"))
        self.cloud = types.SimpleNamespace(call=lambda action, **opts: (
            {"serviceoffering": [{"id": "small", "name": "Small"}]} if action == "listServiceOfferings"
            else {"virtualmachine": []}))

    def fake_run(self, args, **kwargs):
        output, code = b"", 0
        if args[0] == "icacls":
            pass
        elif args[1] == "plan":
            path = Path(next(x[5:] for x in args if x.startswith("-out=")))
            path.write_bytes(json.dumps(self.data).encode())
        elif args[1:3] == ["show", "-json"]:
            output = Path(args[-1]).read_bytes()
            code = 1 if self.bad_show else 0
        elif args[1:3] == ["show", "-no-color"]:
            output = b"synthetic plan"
        else:
            self.fail(f"unexpected fake command {args[0:2]}")
        return subprocess.CompletedProcess(args, code, output, b"")

    def command(self, mode):
        modules = {"settings": self.settings, "cs_list": self.cloud, "repo_root": types.SimpleNamespace(ROOT=self.repo)}
        with patch.dict(sys.modules, modules), patch.dict(os.environ, USERNAME="fixture"), \
             patch.object(sys, "path", list(sys.path)), patch.object(sys, "argv", [str(self.script), mode]), \
             patch("subprocess.run", self.fake_run), contextlib.redirect_stdout(io.StringIO()), \
             self.assertRaises(SystemExit) as ended:
            runpy.run_path(str(self.script), run_name="__main__")
        return ended.exception.code

    def test_pass_and_recheck(self):
        self.assertEqual(self.command("plan"), 0)
        self.assertEqual(self.command("saved"), 0)

    def test_failed_new_review_invalidates_prior_receipt(self):
        self.assertEqual(self.command("plan"), 0)
        self.data = next(plan for label, plan, must_fail in POLICY["fixtures"]() if must_fail == "ingress")
        self.assertEqual(self.command("plan"), 1)
        self.assertNotEqual(self.command("saved"), 0)

    def test_checker_error_never_creates_receipt(self):
        self.data = {"resource_changes": None}
        self.assertEqual(self.command("plan"), 2)
        self.assertFalse((self.work / "vpc.review.json").exists())
        self.assertNotEqual(self.command("saved"), 0)

    def test_altered_plan_and_legacy_hash_cannot_approve(self):
        self.assertEqual(self.command("plan"), 0)
        (self.work / "vpc.tfplan").write_bytes(b"changed")
        self.assertNotEqual(self.command("saved"), 0)
        (self.work / "vpc.review.json").unlink()
        (self.work / "vpc.tfplan.sha256").write_text("legacy")
        self.assertNotEqual(self.command("saved"), 0)

    def test_unreadable_saved_document_stops(self):
        self.assertEqual(self.command("plan"), 0)
        self.bad_show = True
        self.assertNotEqual(self.command("saved"), 0)
