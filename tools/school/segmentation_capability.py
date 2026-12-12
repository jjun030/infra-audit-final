"""Could this account build an isolated network or a VPC with tiers? Read-only; prints an allowlist of fields."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import cs_list  # noqa: E402

cs_list.READ_ONLY |= {"listApis", "listNetworkOfferings", "listVPCOfferings", "listResourceLimits", "listNetworks",
                      "listVPCs", "listPublicIpAddresses"}


def show(title, command, pick, **extra):
    try:
        print(title, flush=True)
        for line in pick(cs_list.call(command, **extra)):
            print("  ", line, flush=True)
    except SystemExit as error:
        print("   unavailable:", error, flush=True)
    except Exception as error:
        print("   unavailable:", type(error).__name__, flush=True)


def services(offering):
    return sorted(s["name"] for s in offering.get("service", []))


WANTED = ("createNetwork", "createVPC", "createNetworkACL", "createNetworkACLList", "associateIpAddress",
          "createPortForwardingRule", "createFirewallRule", "createEgressFirewallRule", "addNicToVirtualMachine")
LIMITS = {"0": "instances", "1": "public ip", "6": "networks", "7": "vpc", "8": "cpu", "9": "memory MiB"}
show("commands offered", "listApis",
     lambda r: [f"{n}: {n in {a['name'] for a in r.get('api', [])}}" for n in WANTED])
show("isolated network offerings", "listNetworkOfferings",
     lambda r: [f"{o['name']} vpc={o.get('forvpc')} services={services(o)}" for o in r.get("networkoffering", [])],
     guestiptype="Isolated", state="Enabled")
show("vpc offerings", "listVPCOfferings",
     lambda r: [f"{o['name']} services={services(o)}" for o in r.get("vpcoffering", [])], state="Enabled")
show("limits", "listResourceLimits",
     lambda r: [f"{LIMITS[str(x['resourcetype'])]}: {x['max']}" for x in r.get("resourcelimit", [])
                if str(x.get("resourcetype")) in LIMITS])
show("in use, counts only", "listNetworks",
     lambda r: [f"networks visible {len(r.get('network', []))} "
                f"types {sorted(n.get('type', '?') for n in r.get('network', []))}"], listall="true")
show("vpcs", "listVPCs", lambda r: [f"count {len(r.get('vpc', []))}"], listall="true")
show("public addresses", "listPublicIpAddresses",
     lambda r: [f"allocated {len(r.get('publicipaddress', []))} "
                f"source-nat {sum(bool(a.get('issourcenat')) for a in r.get('publicipaddress', []))}"], listall="true")
