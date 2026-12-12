"""tools/usb-spool-test.py rehearsed on one device (added 2026-12-07; loopback, throw-away tokens).

The real run needs a USB stick on the user's PC. Here both folders are on one disk (--allow-same-device), which checks
the script's steps and its comparison, not device independence. A second run deletes 3 events from the USB copy
before the PC copy is moved aside: the script must count them as missing and fail. Without --allow-same-device it
must refuse to run on one disk.
"""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def run(*extra):
    with tempfile.TemporaryDirectory(prefix="auditlab-usb-") as temp:
        usb, pc = Path(temp) / "usb", Path(temp) / "pc"
        usb.mkdir(), pc.mkdir()
        done = subprocess.run([sys.executable, "tools/usb-spool-test.py", "--usb", str(usb), "--pc", str(pc),
                               "--count", "60", *extra], capture_output=True, cwd=ROOT)
        return done.returncode, done.stdout.decode("utf-8", "replace")


class UsbSpool(unittest.TestCase):
    def test_rehearsal_passes(self):
        code, out = run("--allow-same-device")
        self.assertEqual(code, 0, out)
        report = json.loads((ROOT / "evidence/local/34-usb-spool-recovery-rehearsal.json").read_text("utf-8"))
        self.assertEqual(report["usb_only_replay"]["missing"], 0)
        self.assertEqual(report["usb_only_replay"]["cli"]["unreadable_spools"], 1)
        self.assertEqual(report["pc_copy_returned"]["store_rows_added"], 0)

    def test_loss_on_usb_is_reported(self):
        code, out = run("--allow-same-device", "--drop-from-usb", "3")
        self.assertEqual(code, 1, out)
        report = json.loads((ROOT / "evidence/local/34-usb-spool-recovery-rehearsal-injected-loss.json").read_text("utf-8"))
        self.assertEqual(report["usb_only_replay"]["missing"], 3)
        self.assertEqual(report["result"], "FAIL")

    def test_refuses_one_disk(self):
        code, out = run()
        self.assertEqual(code, 2, out)
        self.assertIn("STOP", out)


if __name__ == "__main__":
    unittest.main()
