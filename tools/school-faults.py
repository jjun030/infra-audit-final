"""VM power-off and network partitions on auditlab-collector-1, and on nothing else.

  python tools/school-faults.py poweroff|partition-client|partition-store --config CLIENT.json --use 1|2

CLIENT.json sits in <work>/pki, next to <work>/cs_list.py and nodes.py (tools/school).
"""
import argparse
import base64
import hashlib
import hmac
import importlib.util
import json
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("school_experiment", ROOT / "tools" / "school-experiment.py")
school = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = school
spec.loader.exec_module(school)

NODE, NAME = "collector-1", "auditlab-collector-1"
RULES = {
    "partition-client": ("INPUT", "-p", "tcp", "--dport", "8443", "-j", "DROP"),
    "partition-store": ("OUTPUT", "-p", "tcp", "--dport", "9443", "-j", "DROP"),
}


class Faulty(school.Remote):
    def __init__(self, config, mode):
        super().__init__(config)
        self.mode = mode
        if mode == "poweroff":
            sys.path.insert(0, str(Path(config).resolve().parent.parent))
            import cs_list

            self.api = cs_list
            state = json.loads((ROOT / "terraform" / "school" / "terraform.tfstate").read_text())
            found = [item["attributes"]["id"] for resource in state["resources"] if resource["mode"] == "managed"
                     for item in resource["instances"]
                     if item.get("index_key") == NODE and item["attributes"]["name"] == NAME]
            cloud = [v["id"] for v in cs_list.call("listVirtualMachines", listall="true")["virtualmachine"]
                     if v["name"] == NAME]
            if len(found) != 1 or found != cloud:
                raise SystemExit("collector-1 in state and in the cloud differ; refusing")
            self.vm = found[0]

    def cpu(self):
        return {}  # /proc/stat restarts with the VM, so node CPU would be meaningless here

    def api_call(self, **params):
        if params["command"] not in ("stopVirtualMachine", "startVirtualMachine", "queryAsyncJobResult"):
            raise ValueError("command not allowed")
        if "id" in params and params["id"] != self.vm:
            raise ValueError("only collector-1 may be changed")
        key, secret = self.api.credentials()
        params.update(response="json", apiKey=key)
        quote = lambda v: urllib.parse.quote(str(v), safe="*")
        query = "&".join(f"{k}={quote(v)}" for k, v in sorted(params.items(), key=lambda kv: kv[0].lower()))
        sign = base64.b64encode(hmac.new(secret.encode(), query.lower().encode(), hashlib.sha1).digest()).decode()
        url = f"{self.api.ENDPOINT}?{query}&signature={quote(sign)}"
        try:
            with urllib.request.build_opener(self.api.NoRedirect).open(url, timeout=30) as response:
                return next(iter(json.load(response).values()))
        except Exception as error:
            raise RuntimeError(f"{params['command']}: {type(error).__name__}") from None  # never echo the URL

    def job(self, **params):
        job_id = self.api_call(**params)["jobid"]
        deadline = time.monotonic() + 180
        while time.monotonic() < deadline:
            status = self.api_call(command="queryAsyncJobResult", jobid=job_id).get("jobstatus")
            if status == 1:
                return
            if status == 2:
                break
            time.sleep(1)
        raise RuntimeError(f"{params['command']} did not succeed")

    def stop(self, node):
        assert node == NODE
        if self.mode == "poweroff":
            self.job(command="stopVirtualMachine", id=self.vm, forced="true")
            return
        rule = RULES[self.mode]
        # A watchdog on the VM removes the rule even if this PC loses the VPN mid-run.
        self.ssh(node, "sudo", "systemd-run", "--quiet", "--collect", "--on-active=120", "/usr/sbin/iptables", "-D", *rule)
        self.ssh(node, "sudo", "iptables", "-I", rule[0], "1", *rule[1:])

    def start(self, node):
        assert node == NODE
        if self.mode == "poweroff":
            self.job(command="startVirtualMachine", id=self.vm)
        else:
            chain, *match = RULES[self.mode]
            self.ssh(node, "sudo", "sh", "-c",
                     f"while iptables -C {chain} {' '.join(match)} 2>/dev/null; do iptables -D {chain} {' '.join(match)}; done")
        context = school.ssl.create_default_context(cafile=self.ca)
        school.wait_ready(self, context, limit=150)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=("poweroff", *RULES))
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--use", type=int, choices=(1, 2), default=2)
    parser.add_argument("--round", type=int, default=1)
    args = parser.parse_args()
    target = Faulty(args.config, args.mode)
    assert list(target.collectors)[0] == NODE
    events, window = (600, (8, 25)) if args.mode == "poweroff" else (300, (5, 17))
    result = school.run(target, f"fault-{args.mode}-c{args.use}-r{args.round}", events, 20, reads=False,
                        rate=10, fault=window, use=args.use)
    run_id, rows, metrics, ids, timeline = result
    done = sorted(r["completed_s"] for r in rows if r["success"])
    metrics["longest_gap_between_successes_s"] = max((b - a for a, b in zip(done, done[1:])), default=None)
    metrics["fault"] = args.mode
    school.save(ROOT / "evidence" / "school" / "followup", result)
    print("longest gap between successes", round(metrics["longest_gap_between_successes_s"] or 0, 2), "s;",
          "fault errors", metrics["fault_errors"] or "none", "; causes", metrics["error_causes"])


if __name__ == "__main__":
    main()
