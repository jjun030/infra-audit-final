"""Read-only CloudStack inventory.

Credentials stay in memory. The signed URL is never printed, including on errors,
and only an allowlist of response fields is printed, with addresses masked.
"""
import base64
import hashlib
import hmac
import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ENDPOINT = "https://dku.kloud.zone/client/api"
READ_ONLY = {"listNetworks", "listVirtualMachines", "listServiceOfferings", "listResourceLimits"}
SECRET_FILE = Path(__file__).resolve().parent.parent / "secret.tfvars"  # <work>\..\secret.tfvars


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):  # never carry the key to another host
        return None


def credentials():
    if not SECRET_FILE.exists():
        raise SystemExit(f"missing {SECRET_FILE}: put api_key and secret_key there (outside the repository)")
    text = SECRET_FILE.read_text(encoding="utf-8-sig")
    found = dict(re.findall(r'(?m)^\s*(api_key|secret_key)\s*=\s*"([^"\r\n]*)"', text))
    return found["api_key"], found["secret_key"]


def mask(value):
    return re.sub(r"\b(\d{1,3}\.\d{1,3})\.\d{1,3}\.\d{1,3}", r"\1.x.x", str(value))


def call(command, **extra):
    assert command in READ_ONLY
    key, secret = credentials()
    params = dict(extra, command=command, response="json", apiKey=key)
    quote = lambda v: urllib.parse.quote(str(v), safe="*")
    query = "&".join(f"{k}={quote(v)}" for k, v in sorted(params.items(), key=lambda kv: kv[0].lower()))
    digest = hmac.new(secret.encode(), query.lower().encode(), hashlib.sha1).digest()
    url = f"{ENDPOINT}?{query}&signature={quote(base64.b64encode(digest).decode())}"
    try:
        with urllib.request.build_opener(NoRedirect).open(url, timeout=30) as response:
            body = json.load(response)
    except urllib.error.HTTPError as error:
        raise SystemExit(f"{command}: HTTP {error.code}") from None
    except Exception as error:
        raise SystemExit(f"{command}: {type(error).__name__}") from None
    return next(iter(body.values()))


if __name__ == "__main__":
    print("## networks")
    for n in call("listNetworks", listall="true").get("network", []):
        print(" | ".join(str(x) for x in (n.get("name"), n.get("id"), n.get("type"), mask(n.get("cidr")))))

    print("## virtual machines")
    vms = call("listVirtualMachines", listall="true").get("virtualmachine", [])
    for v in sorted(vms, key=lambda v: v.get("name", "")):
        print(" | ".join(str(x) for x in (mask(v.get("name")), v.get("state"), v.get("created"),
                                          v.get("cpunumber"), v.get("memory"))))
    print("totals vms", len(vms), "cpu", sum(v.get("cpunumber", 0) for v in vms),
          "memory_mib", sum(v.get("memory", 0) for v in vms))

    print("## offering")
    for o in call("listServiceOfferings", name="Small").get("serviceoffering", []):
        print(o.get("name"), "cpu", o.get("cpunumber"), "memory_mib", o.get("memory"))

    print("## limits")
    names = {"0": "instances", "8": "cpu", "9": "memory_mib"}
    for item in call("listResourceLimits").get("resourcelimit", []):
        if str(item.get("resourcetype")) in names:
            print(names[str(item["resourcetype"])], item.get("max"))
