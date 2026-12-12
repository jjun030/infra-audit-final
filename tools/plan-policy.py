"""Review a Terraform JSON plan from stdin; produce only counts and policy results."""
import collections
import json
import re
import sys

plan = json.load(sys.stdin)
changes = [change for change in plan.get("resource_changes", []) if change["mode"] == "managed"]
operations = collections.Counter(action for entry in changes for action in entry["change"]["actions"])
scope = all(entry["type"] == "cloudstack_instance" and
            re.fullmatch(r'cloudstack_instance\.node\["(?:store|collector-[12])"\]', entry["address"]) and
            entry["change"]["actions"] in (["create"], ["no-op"])
            for entry in changes)
network = sys.argv[1]
placement = bool(changes) and all(
    (entry["change"].get("after") or {}).get("network_id") == network and
    (entry["change"].get("after") or {}).get("zone") == "DKU"
    for entry in changes
)
print(f"EVIDENCE managed_creates={operations['create']}")
print(f"EVIDENCE policy_scope_no_updates_or_deletes={int(scope)}")
print(f"EVIDENCE policy_approved_zone_network={int(placement)}")
raise SystemExit(0 if scope and placement else 1)
