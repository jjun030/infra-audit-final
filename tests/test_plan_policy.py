"""The VPC plan policy judges full, partial and mixed plans, and fails when its own fixtures are judged wrongly.

Added 2026-12-06 after evidence/school/87: there the open-ingress fixture edited an ACL rule that already existed
(no-op), the old check skipped no-op resources, so the fixture was not refused (0) and the script still exited 0.
Synthetic plans only; nothing is planned or applied.
"""
import copy
import importlib.util
import json
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "tools" / "plan-policy-vpc.py"
spec = importlib.util.spec_from_file_location("plan_policy_vpc", SCRIPT)
policy = importlib.util.module_from_spec(spec)
spec.loader.exec_module(policy)
R = policy.resource


def final_plan(existing=()):
    """The final VPC's 16 resources; names in `existing` are already in state (no-op)."""
    acl = lambda cidrs, port: {"rule": [{"traffic_type": "ingress", "cidr_list": cidrs, "ports": [port]}]}
    items = [R("cloudstack_vpc", "main", {"name": "auditlab-vpc"}),
             R("cloudstack_network_acl", "app", {"name": "auditlab-vpc-app-acl"}),
             R("cloudstack_network_acl", "data", {"name": "auditlab-vpc-data-acl"}),
             R("cloudstack_network_acl_rule", "app", acl(["203.0.113.7/32"], "8443")),
             R("cloudstack_network_acl_rule", "data", acl(["203.0.113.7/32", "172.30.1.0/24"], "9443")),
             R("cloudstack_network", "app", {"name": "auditlab-vpc-app"}),
             R("cloudstack_network", "data", {"name": "auditlab-vpc-data"}),
             R("cloudstack_ipaddress", "app", {}), R("cloudstack_ipaddress", "data", {}),
             R("cloudstack_port_forward", "app", {"forward": [{"private_port": 8443}, {"private_port": 22}]}),
             R("cloudstack_port_forward", "data", {"forward": [{"private_port": 22}]})]
    for role in ("collector-1", "collector-2", "store", "replica", "backup"):
        items.append(R("cloudstack_instance", role, {"name": f"auditlab-vpc-{role}", "root_disk_size": 20,
                                                     "service_offering": "small"}))
    for c in items:
        if c["address"] in existing or c["type"] in existing:
            c["change"]["actions"] = ["no-op"]
    return {"resource_changes": items}


def run(plan):
    done = subprocess.run([sys.executable, "-I", str(SCRIPT), "small"], input=json.dumps(plan), capture_output=True,
                          text=True, timeout=60)
    return done.returncode, done.stdout


class PlanPolicy(unittest.TestCase):
    def test_full_create_passes(self):
        code, out = run(final_plan())
        self.assertEqual(code, 0, out)
        self.assertIn("EVIDENCE create cloudstack_instance=5", out)
        self.assertIn("EVIDENCE policy_fixtures_as_intended=1", out)

    def test_partial_create_like_87(self):
        # As in 87: the network side exists already; 3 VMs and 2 port forwards remain to be created.
        existing = {"cloudstack_vpc", "cloudstack_network_acl", "cloudstack_network_acl_rule", "cloudstack_network",
                    "cloudstack_ipaddress", "cloudstack_instance.store", "cloudstack_instance.replica"}
        code, out = run(final_plan(existing))
        self.assertEqual(code, 0, out)
        self.assertIn("EVIDENCE create cloudstack_instance=3", out)
        self.assertIn("EVIDENCE existing cloudstack_network_acl_rule=2", out)
        self.assertNotIn("WRONG", out)

    def test_open_ingress_on_an_existing_rule_is_refused(self):
        plan = final_plan({"cloudstack_network_acl_rule"})
        plan["resource_changes"][3]["change"]["after"]["rule"][0]["cidr_list"] = ["0.0.0.0/0"]
        code, out = run(plan)
        self.assertEqual(code, 1, out)
        self.assertIn("EVIDENCE policy_ingress=0", out)

    def test_six_vms_in_total_is_refused_even_if_five_exist(self):
        plan = final_plan({"cloudstack_instance"})
        plan["resource_changes"].append(R("cloudstack_instance", "extra", {"name": "auditlab-vpc-extra", "root_disk_size": 20,
                                                                          "service_offering": "small"}))
        code, out = run(plan)
        self.assertEqual(code, 1, out)
        self.assertIn("EVIDENCE policy_size=0", out)

    def test_wrongly_judged_fixture_fails_the_run(self):
        # Re-create the old mistake (no-op resources skipped by rules 2-4) and the self-test must notice it.
        original = policy.check

        def old_check(plan, small_offering=None):
            trimmed = copy.deepcopy(plan)
            trimmed["resource_changes"] = [c for c in trimmed["resource_changes"] if c["change"]["actions"] != ["no-op"]]
            return original(trimmed, small_offering)

        policy.check = old_check
        try:
            self.assertFalse(policy.self_test())
        finally:
            policy.check = original
        self.assertTrue(policy.self_test())


class Verdict(unittest.TestCase):
    """Added 2026-12-07: one verdict() for the checker and tools/fresh-folder-check.py (it once looked for a line the
    checker no longer prints, so a compliant plan was reported as FAILED)."""

    def test_exit_codes_and_lines_agree(self):
        code, out = run(final_plan())
        self.assertEqual((code, policy.verdict(code, out)), (0, "pass"))
        self.assertIn("EVIDENCE verdict=pass", out)
        plan = final_plan()
        plan["resource_changes"][3]["change"]["after"]["rule"][0]["cidr_list"] = ["0.0.0.0/0"]
        code, out = run(plan)
        self.assertEqual((code, policy.verdict(code, out)), (1, "violation"))

    def test_checker_errors_are_never_read_as_pass_or_violation(self):
        lines = "\n".join(f"EVIDENCE policy_{r}=1" for r in policy.RULES)
        self.assertEqual(policy.verdict(0, lines + "\nEVIDENCE policy_fixtures_as_intended=1"), "pass")
        self.assertEqual(policy.verdict(2, lines + "\nEVIDENCE policy_fixtures_as_intended=0"), "checker_error")
        self.assertEqual(policy.verdict(1, "Traceback (most recent call last):\nKeyError: 'mode'"), "checker_error")
        self.assertEqual(policy.verdict(0, "EVIDENCE policy_fixture_open_ingress_refused=1"), "checker_error")  # old output
        broken = lines.replace("policy_ingress=1", "policy_ingress=0") + "\nEVIDENCE policy_fixtures_as_intended=1"
        self.assertEqual(policy.verdict(0, broken), "checker_error")  # exit 0 with a failed rule is inconsistent
        code, out = subprocess.run([sys.executable, "-I", str(SCRIPT), "small"], input='{"resource_changes": [',
                                   capture_output=True, text=True, timeout=60).returncode, ""
        self.assertEqual(code, 2)

    def test_fresh_folder_check_reads_the_verdict(self):
        import tempfile
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder) / "offline.txt"
            done = subprocess.run([sys.executable, "-I", "-X", "utf8", str(ROOT / "tools" / "fresh-folder-check.py"), str(out),
                                   "--offline-policy"], capture_output=True, text=True, timeout=120)
            text = out.read_text("utf-8")
        self.assertEqual(done.returncode, 0, text)
        for expected in ("verdict pass (expected pass)", "verdict violation (expected violation)",
                         "plan cut off (unreadable) -> exit 2, verdict checker_error (expected checker_error)"):
            self.assertIn(expected, text)
        self.assertNotIn("FAILED", text)


if __name__ == "__main__":
    unittest.main()
