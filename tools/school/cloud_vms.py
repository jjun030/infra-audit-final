"""The account's VM list from the CloudStack API (read-only), without addresses."""
import sys
from pathlib import Path

work = Path(__file__).resolve().parent
sys.path.insert(0, str(work))
import cs_list  # noqa: E402

vms = cs_list.call("listVirtualMachines", listall="true").get("virtualmachine", [])
print("CloudStack listVirtualMachines")
for vm in sorted(vms, key=lambda v: v["name"]):
    print(f"  {vm['name']:<24} {vm['state']:<10} {vm.get('serviceofferingname', ''):<8} created {vm['created']}")
print(f"total {len(vms)}, auditlab {sum(v['name'].startswith('auditlab-') for v in vms)}")
