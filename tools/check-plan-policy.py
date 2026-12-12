"""Exercise the plan gate with invented plan JSON; never call a cloud API."""
import copy
import json
import subprocess
import sys

network = "fixture-network"
valid = {"resource_changes": [{"mode": "managed", "type": "cloudstack_instance",
          "address": 'cloudstack_instance.node["store"]',
          "change": {"actions": ["create"], "after": {"network_id": network, "zone": "DKU"}}}]}
cases = {"creation": (valid, 0)}
replace = copy.deepcopy(valid)
replace["resource_changes"][0]["change"]["actions"] = ["delete", "create"]
cases["replacement"] = replace, 1
foreign = copy.deepcopy(valid)
foreign["resource_changes"][0]["change"]["after"]["network_id"] = "other"
cases["foreign_network"] = foreign, 1
existing = copy.deepcopy(valid)
existing["resource_changes"][0]["address"] = "cloudstack_instance.existing"
cases["existing_resource"] = existing, 1
for name, (plan, exit_code) in cases.items():
    result = subprocess.run([sys.executable, "tools/plan-policy.py", network],
                            input=json.dumps(plan), text=True, capture_output=True)
    print(f"EVIDENCE policy_fixture_{name}={int(result.returncode == exit_code)}")
    assert result.returncode == exit_code, result.stderr
