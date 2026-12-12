"""Why the packet rules are ufw rather than cloudstack_security_group. Read-only."""
import re
import sys
from pathlib import Path

work = Path(__file__).resolve().parent
sys.path.insert(0, str(work))
import cs_list  # noqa: E402

cs_list.READ_ONLY |= {"listZones", "listNetworks", "listApis"}
network = re.search(r'(?m)^shared_network_id\s*=\s*"([^"]+)"', (work / "school.tfvars").read_text()).group(1)


def show(title, command, pick, **extra):
    try:
        print(title, pick(cs_list.call(command, **extra)), flush=True)
    except (SystemExit, Exception) as error:
        print(title, "unavailable:", type(error).__name__, str(error) if isinstance(error, SystemExit) else "", flush=True)


show("zones", "listZones", lambda r: [{k: z.get(k) for k in ("name", "networktype", "securitygroupsenabled")}
                                      for z in r.get("zone", [])])
show("network used by this lab", "listNetworks",
     lambda r: [{"type": n.get("type"), "services": sorted(s["name"] for s in n.get("service", []))}
                for n in r.get("network", []) if n["id"] == network], listall="true")
show("security group and ACL commands", "listApis",
     lambda r: sorted(a["name"] for a in r.get("api", [])
                      if re.match(r"(create|authorize)(SecurityGroup|NetworkACL|Firewall)", a["name"])))
