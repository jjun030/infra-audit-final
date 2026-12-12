"""Policy for the VPC plan (stdin, terraform show -json). Prints only counts and results.

1. scope: the plan only creates, known resource types, every name starts with auditlab-vpc
2. size: at most 5 VMs in total (new and already existing), Small service offering, 20 GB disks
3. ingress: no 0.0.0.0/0; only a single /32 or the VPC's own range
4. port forwarding: only to SSH (22) or the collector port (8443)

Scope of each rule (2026-12-06). A plan can be a full create, a partial create after an earlier partial apply, or
mixed with resources that already exist ("no-op"). Rule 1 judges the changes. Rules 2-4 judge every managed
resource the plan leaves in place, so an existing ACL rule or port forward is checked too, not skipped. The counts
of created and existing resources are printed so the reader sees which case it was.

Self-test. Before judging, the same rules are run on built-in fixtures: one compliant plan that must pass and
plans that must be refused (open SSH ingress, a port forward to 9443, a foreign name, a delete). If any fixture is
judged wrongly the script exits 2, whatever the real plan looks like. Exit 1 means the real plan broke a rule.

Verdict (2026-12-07). The last line is `EVIDENCE verdict=pass|violation|checker_error`, and verdict() is the one
place that turns an exit code and output into that word; tools/fresh-folder-check.py and tests use it too.
pass needs exit 0, every fixture as intended and all four policies 1. violation needs exit 1, every fixture as
intended and at least one policy 0. Anything else (exit 2, a crash, an unreadable plan, missing lines) is
checker_error, so a broken checker is never read as a passing or merely failing plan.
"""
import collections
import copy
import ipaddress
import json
import re
import sys

TYPES = {"cloudstack_vpc", "cloudstack_network", "cloudstack_network_acl", "cloudstack_network_acl_rule",
         "cloudstack_ipaddress", "cloudstack_port_forward", "cloudstack_instance"}
VPC = ipaddress.ip_network("172.30.0.0/16")


def managed(plan):
    return [c for c in plan.get("resource_changes", []) if c["mode"] == "managed"]


def check(plan, small_offering=None):
    resources = managed(plan)
    changes = [c for c in resources if c["change"]["actions"] != ["no-op"]]
    # What exists once the plan is applied: creates and untouched resources (a delete leaves nothing to judge).
    present = [c for c in resources if "delete" not in c["change"]["actions"]]
    after = lambda c: c["change"].get("after") or {}
    named = [after(c).get("name") for c in changes if "name" in after(c)]
    scope = bool(changes) and all(c["type"] in TYPES and c["change"]["actions"] == ["create"] for c in changes) \
        and all(str(n).startswith("auditlab-vpc") for n in named)
    vms = [after(c) for c in present if c["type"] == "cloudstack_instance"]
    size = 0 < len(vms) <= 5 and all(v.get("root_disk_size") == 20 for v in vms) and \
        (small_offering is None or all(v.get("service_offering") == small_offering for v in vms))
    ingress = True
    for c in present:
        if c["type"] == "cloudstack_network_acl_rule":
            for rule in after(c).get("rule", []):
                if rule.get("traffic_type") == "ingress":
                    for cidr in rule["cidr_list"]:
                        net = ipaddress.ip_network(cidr)
                        ingress &= net.prefixlen == 32 or net.subnet_of(VPC)
    forwards = all(int(f["private_port"]) in (22, 8443) for c in present if c["type"] == "cloudstack_port_forward"
                   for f in after(c).get("forward", []))
    counts = collections.Counter(("create" if c["change"]["actions"] == ["create"] else
                                  "existing" if c["change"]["actions"] == ["no-op"] else "other", c["type"]) for c in resources)
    return dict(scope=scope, size=size, ingress=ingress, forwards=forwards), counts


RULES = ("scope", "size", "ingress", "forwards")
EXIT = {"pass": 0, "violation": 1, "checker_error": 2}


def verdict(code, text):
    """pass / violation / checker_error from an exit code and the printed EVIDENCE lines."""
    found = dict(re.findall(r"EVIDENCE (policy_\w+)=(\d)", text))
    rules = [found.get(f"policy_{r}") for r in RULES]
    if found.get("policy_fixtures_as_intended") != "1" or None in rules:
        return "checker_error"
    if code == 0 and all(r == "1" for r in rules):
        return "pass"
    if code == 1 and "0" in rules:
        return "violation"
    return "checker_error"


def resource(kind, name, after, actions=("create",)):
    return {"address": f"{kind}.{name}", "mode": "managed", "type": kind, "name": name,
            "change": {"actions": list(actions), "after": after}}


def compliant():
    """A small plan of the final shape: one VM, one ACL rule from a /32, one port forward to SSH."""
    return {"resource_changes": [
        resource("cloudstack_vpc", "main", {"name": "auditlab-vpc"}),
        resource("cloudstack_instance", "node", {"name": "auditlab-vpc-store", "root_disk_size": 20, "service_offering": "small"}),
        resource("cloudstack_network_acl_rule", "data",
                 {"rule": [{"traffic_type": "ingress", "cidr_list": ["203.0.113.7/32", "172.30.1.0/24"], "ports": ["22"]}]}),
        resource("cloudstack_port_forward", "data", {"forward": [{"private_port": 22, "public_port": 2203}]}),
    ]}


def fixtures():
    """(label, plan, rule that must fail). The compliant plan, in full and partial form, must fail none."""
    out = [("compliant", compliant(), None)]
    partial = compliant()
    for c in partial["resource_changes"][:3]:
        c["change"]["actions"] = ["no-op"]  # created by an earlier partial apply
    out.append(("compliant, partly existing", partial, None))
    plan = compliant()
    plan["resource_changes"][2]["change"]["after"]["rule"][0]["cidr_list"] = ["0.0.0.0/0"]
    out.append(("open SSH ingress", plan, "ingress"))
    plan = compliant()
    for c in plan["resource_changes"][:3]:
        c["change"]["actions"] = ["no-op"]
    plan["resource_changes"][2]["change"]["after"]["rule"][0]["cidr_list"] = ["0.0.0.0/0"]
    out.append(("open SSH ingress on an existing rule", plan, "ingress"))
    plan = compliant()
    plan["resource_changes"][3]["change"]["after"]["forward"][0]["private_port"] = 9443
    out.append(("port forward to the store", plan, "forwards"))
    plan = compliant()
    plan["resource_changes"][1]["change"]["after"]["name"] = "node-a"
    out.append(("foreign VM name", plan, "scope"))
    plan = compliant()
    plan["resource_changes"].append(resource("cloudstack_instance", "other", {"name": "auditlab-vpc-old"}, ("delete",)))
    out.append(("plan deletes a VM", plan, "scope"))
    return out


def self_test():
    """True when every fixture is judged as intended (offering checked, so a wrong offering would show too)."""
    good = True
    for label, plan, must_fail in fixtures():
        result, _ = check(copy.deepcopy(plan), "small")
        expected = {rule: rule != must_fail for rule in result}
        ok = result == expected
        good &= ok
        print(f"EVIDENCE fixture[{label}] {'as intended' if ok else 'WRONG ' + json.dumps(result)}")
    return good


def main(raw, small_offering):
    fixtures_ok = self_test()
    try:
        document = json.loads(raw)
        result, counts = check(document, small_offering)
    except (ValueError, KeyError, TypeError, AttributeError) as error:
        print(f"EVIDENCE plan_unreadable={type(error).__name__}")
        print("EVIDENCE verdict=checker_error")
        return EXIT["checker_error"]
    for (action, kind), count in sorted(counts.items()):
        print(f"EVIDENCE {action} {kind}={count}")
    for name, ok in result.items():
        print(f"EVIDENCE policy_{name}={int(ok)}")
    print(f"EVIDENCE policy_fixtures_as_intended={int(fixtures_ok)}")
    word = "checker_error" if not fixtures_ok else "pass" if all(result.values()) else "violation"
    print(f"EVIDENCE verdict={word}")
    return EXIT[word]


if __name__ == "__main__":
    try:
        code = main(sys.stdin.read(), sys.argv[1] if len(sys.argv) > 1 else None)
    except Exception as error:  # noqa: BLE001 - a crash must not look like exit 1 (a plan that broke a rule)
        print(f"EVIDENCE checker_crashed={type(error).__name__}")
        print("EVIDENCE verdict=checker_error")
        code = EXIT["checker_error"]
    raise SystemExit(code)
