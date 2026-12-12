"""Store failover, simulated host failure and restore rounds, on the three auditlab VMs in this module's state only.

  python tools/school-failover.py check        --config CLIENT.json    # read-only
  python tools/school-failover.py store-off    --config CLIENT.json    # force-stop auditlab-store, then start it
  python tools/school-failover.py store-loss   --config CLIENT.json    # its journal is moved aside, not deleted
  python tools/school-failover.py all-off      --config CLIENT.json    # force-stop all three, then start them
  python tools/school-failover.py both-loss    --config CLIENT.json    # both journals moved aside, restore the backup

Every fault mode refuses to start until both stores can reach each other. No firewall rule is changed.
"""
import argparse
import base64
import concurrent.futures
import datetime as dt
import hashlib
import hmac
import importlib.util
import json
import subprocess
import sys
import time
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("school_resilience", ROOT / "tools" / "school-resilience.py")
resilience = importlib.util.module_from_spec(spec)
spec.loader.exec_module(resilience)
school = resilience.school

ROLES = ("store", "collector-1", "collector-2")
PRIMARY = ("store", "infra-audit", "/var/lib/private/infra-audit")
REPLICA = ("collector-2", "infra-audit-store", "/var/lib/private/infra-audit-store")
EXPORT = """import gzip, shutil, sqlite3, sys
src = sqlite3.connect('file:/var/lib/auditlab-backup/events-mirror.db?mode=ro', uri=True)
dst = sqlite3.connect('/root/auditlab-restore.db')
src.backup(dst)
assert dst.execute('pragma integrity_check').fetchone()[0] == 'ok'
dst.close()
with gzip.GzipFile(fileobj=sys.stdout.buffer, mode='wb', compresslevel=1) as out:
    shutil.copyfileobj(open('/root/auditlab-restore.db', 'rb'), out, 1 << 20)"""


BACKUP = "collector-1"
STACK, PREFIX = "school", "auditlab"


def use_layout(cfg):
    """Switch every role and path to the VPC layout named in the client file."""
    global ROLES, PRIMARY, REPLICA, BACKUP, STACK, PREFIX
    layout = cfg.get("layout")
    if layout:
        ROLES, BACKUP, STACK, PREFIX = tuple(layout["roles"]), layout["backup"], layout["stack"], layout["prefix"]
        PRIMARY, REPLICA = tuple(layout["primary"]), tuple(layout["replica"])
        resilience.use_layout(cfg)


class Cluster(school.Remote):
    def __init__(self, config, mode, nodes, cloud):
        super().__init__(config)
        use_layout(self.cfg)
        self.mode, self.nodes, self.cloud = mode, nodes, cloud
        private = self.cfg.get("layout", {}).get("private", self.cfg["ssh"]["hosts"])
        self.urls = dict(primary=f"https://{private[PRIMARY[0]]}:9443", replica=f"https://{private[REPLICA[0]]}:9443")
        self.tls = school.ssl.create_default_context(cafile=self.ca)
        state = json.loads((ROOT / "terraform" / STACK / "terraform.tfstate").read_text())
        mine = {item["index_key"]: item["attributes"]["id"]
                for resource in state["resources"]
                if resource["mode"] == "managed" and resource["type"] == "cloudstack_instance"
                for item in resource["instances"]
                if item["index_key"] in ROLES and item["attributes"]["name"] == f"{PREFIX}-{item['index_key']}"}
        live = {vm["name"]: vm["id"] for vm in cloud.call("listVirtualMachines", listall="true")["virtualmachine"]}
        if set(mine) != set(ROLES) or any(live.get(f"{PREFIX}-{role}") != mine[role] for role in ROLES):
            raise SystemExit("the VMs in state and in the cloud differ; refusing")
        self.vms = mine

    def cpu(self):
        return {}

    def two_way(self):
        check = ("curl", "-fsS", "--max-time", "4", "--cacert", "/etc/infra-audit/ca.pem")
        paths = ((PRIMARY[0], self.urls["replica"]), ("collector-1", self.urls["replica"]),
                 (REPLICA[0], self.urls["primary"]))
        return {f"{role}->{'replica' if url == self.urls['replica'] else 'primary'}":
                self.nodes.ssh(role, *check, url + "/health", check=False).returncode == 0 for role, url in paths}

    def api(self, **params):
        if params["command"] not in ("stopVirtualMachine", "startVirtualMachine", "queryAsyncJobResult"):
            raise ValueError("command not allowed")
        if "id" in params and params["id"] not in self.vms.values():
            raise ValueError("not an auditlab VM")
        key, secret = self.cloud.credentials()
        params.update(response="json", apiKey=key)
        quote = lambda v: urllib.parse.quote(str(v), safe="*")
        query = "&".join(f"{k}={quote(v)}" for k, v in sorted(params.items(), key=lambda kv: kv[0].lower()))
        sign = base64.b64encode(hmac.new(secret.encode(), query.lower().encode(), hashlib.sha1).digest()).decode()
        try:
            with urllib.request.build_opener(self.cloud.NoRedirect).open(
                    f"{self.cloud.ENDPOINT}?{query}&signature={quote(sign)}", timeout=30) as response:
                return next(iter(json.load(response).values()))
        except Exception as error:
            raise RuntimeError(f"{params['command']}: {type(error).__name__}") from None  # never echo the URL

    def job(self, command, role, **extra):
        job_id = self.api(command=command, id=self.vms[role], **extra)["jobid"]
        deadline = time.monotonic() + 180
        while time.monotonic() < deadline:
            status = self.api(command="queryAsyncJobResult", jobid=job_id).get("jobstatus")
            if status == 1:
                return
            if status == 2:
                break
            time.sleep(1)
        raise RuntimeError(f"{command} {PREFIX}-{role} did not succeed")

    def remote(self, role, *args):
        ssh = self.cfg["ssh"]
        return ["ssh", "-i", ssh["key"], "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes", "-o", "ConnectTimeout=10",
                "-o", "StrictHostKeyChecking=yes", "-o", f"UserKnownHostsFile={ssh['known_hosts']}",
                "-p", str(ssh.get("ports", {}).get(role, 22)), f"{ssh['user']}@{ssh['hosts'][role]}",
                school.shlex.join(args)]

    def restore_stream(self):
        """Backup role (collector-1 in the old 3-VM layout, the dedicated backup VM in the VPC) to this PC to the store,
        without waiting for the whole copy. A cut stream installs nothing."""
        source = subprocess.Popen(self.remote(BACKUP, "sudo", "python3", "-c", EXPORT),
                                  stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        d = PRIMARY[2]
        sink = subprocess.Popen(self.remote("store", "sudo", "sh", "-c",
                                f"gunzip > {d}/restore.part && chown --reference={d} {d}/restore.part "
                                f"&& chmod 600 {d}/restore.part && mv {d}/restore.part {d}/events.db"),
                                stdin=source.stdout, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        source.stdout.close()
        return source, sink

    def service(self, action, where):
        self.ssh(where[0], "sudo", "systemctl", action, where[1])

    def move_aside(self, where):
        self.service("stop", where)
        self.ssh(where[0], "sudo", "sh", "-c",
                 f"d={where[2]}; a=/root/lost-$(date +%s%N); mkdir $a; mv $d/events.db* $a/")

    def affected(self):
        return ROLES if self.mode == "all-off" else ("store",)

    def stop(self, _):
        if self.mode == "store-loss":
            self.move_aside(PRIMARY)
            return
        with concurrent.futures.ThreadPoolExecutor(len(ROLES)) as pool:
            list(pool.map(lambda role: self.job("stopVirtualMachine", role, forced="true"), self.affected()))

    def start(self, _):
        if self.mode == "store-loss":
            self.service("start", PRIMARY)
        else:
            with concurrent.futures.ThreadPoolExecutor(len(ROLES)) as pool:
                list(pool.map(lambda role: self.job("startVirtualMachine", role), self.affected()))
        school.wait_ready(self, self.tls, limit=200)
        self.up("primary")

    def up(self, label, limit=200):
        """Asked on the store's own VM, so the operator PC needs no path to 9443."""
        role = (PRIMARY if label == "primary" else REPLICA)[0]
        deadline = time.monotonic() + limit
        while time.monotonic() < deadline:
            try:
                if self.nodes.ssh(role, "curl", "-fsS", "--max-time", "3", "--cacert", "/etc/infra-audit/ca.pem",
                                  self.urls[label] + "/health", check=False, timeout=20).returncode == 0:
                    return
            except subprocess.TimeoutExpired:
                pass
            time.sleep(1)
        raise RuntimeError(f"{label} store did not come back")

    def stored(self, session):
        """The primary's IDs, once the primary and the replica hold the same ones."""
        deadline = time.monotonic() + 180
        while True:
            held = []
            for where in (PRIMARY, REPLICA):
                script = school.READ_IDS.replace("/var/lib/infra-audit/", where[2].replace("/private", "") + "/")
                try:
                    held.append(json.loads(self.ssh(where[0], "sudo", "python3", "-c", script, session)))
                except (OSError, ValueError, RuntimeError, subprocess.CalledProcessError):
                    break
            if len(held) == 2 and (set(held[0]) == set(held[1]) or time.monotonic() > deadline):
                self.differing = len(set(held[0]) ^ set(held[1]))
                return held[0]
            if time.monotonic() > deadline:
                raise RuntimeError("the journals could not be read")
            time.sleep(3)


def fault_round(cluster, number):
    events, window = (1400, (10, 45)) if cluster.mode == "all-off" else (700, (10, 40))
    result = school.run(cluster, f"failover-{cluster.mode}-retain-r{number}", events, 40, reads=False, rate=10,
                        fault=window, retain=True)
    rows, metrics, ids = result[1], result[2], result[3]
    sent = set(ids["sent"])
    deadline = time.monotonic() + 75
    while True:
        found = resilience.locate(cluster.nodes, sent)
        if all(set(found[label]) == sent for label in found) or time.monotonic() > deadline:
            break
        time.sleep(5)
    done = sorted(row["completed_s"] for row in rows if row["success"])
    metrics.update(fault=cluster.mode, firewall_changed=False, stores_differ_by=cluster.differing,
                   missing={label: len(sent - set(have)) for label, have in found.items()},
                   longest_gap_between_successes_s=max((b - a for a, b in zip(done, done[1:])), default=None))
    if cluster.differing or any(metrics["missing"].values()):
        metrics["slo_misses"].append("copies did not converge")
    ids["found"] = found
    return result


def both_loss(cluster, number):
    run_id = f"{dt.datetime.now(dt.timezone.utc):%Y%m%dT%H%M%S%fZ}-failover-both-loss-runbook-r{number}"
    session, urls = "run-" + uuid.uuid4().hex[:16], list(cluster.collectors.values())
    sender = school.Sender(str(cluster.spools / f"{run_id}.db"), urls, cluster.write_token, cluster.ca)
    rows, timeline, marks, groups, origin = [], [], {}, {}, time.perf_counter()

    def mark(step):
        marks[step] = time.perf_counter() - origin
        timeline.append(dict(step=step, utc=school.now(), t_s=marks[step]))

    def send(phase, count):
        groups[phase] = set()
        for index in range(count):
            item = dict(id=uuid.uuid4().hex, session=session, action="test", result="ok", at=school.now())
            sender.enqueue(item)
            ok, tries = sender.deliver(item, index % len(urls))
            rows.append(dict(phase=phase, index=index, id=item["id"], success=int(ok), attempts=tries))
            groups[phase].add(item["id"])
            time.sleep(.1)

    send("in_backup", 100)
    deadline = time.monotonic() + 90
    while set(resilience.locate(cluster.nodes, groups["in_backup"])["backup"]) != groups["in_backup"]:
        if time.monotonic() > deadline:
            raise RuntimeError("backup did not catch up")
        time.sleep(1)
    mark("backup_holds_first_batch")
    send("after_backup", 50)
    time.sleep(3)
    sender.drain()
    mark("failure_started")
    with concurrent.futures.ThreadPoolExecutor(2) as pool:  # the two losses are meant to be simultaneous
        list(pool.map(cluster.move_aside, (PRIMARY, REPLICA)))
    mark("both_journals_lost")
    replica_down = True
    try:
        try:
            mark("restore_started")
            pipes = cluster.restore_stream()
            send("during_outage", 5)
            if any(pipe.wait(180) for pipe in pipes):
                raise RuntimeError("restore stream failed")
        finally:
            cluster.service("start", PRIMARY)
        cluster.up("primary")
        school.wait_ready(cluster, cluster.tls, limit=60)
        mark("restored_and_readable")
        before = cluster.nodes.ssh("store", "sudo", "python3", "-c", school.READ_IDS, session).stdout
        restored = set(json.loads(before))  # the primary alone: waiting for the replica here would inflate the RTO
        replay_by = time.monotonic() + 180
        while not all(ok for ok, _ in sender.drain()) and time.monotonic() < replay_by:
            time.sleep(1)
        mark("replay_finished")
        # The replica rejoins after the replay, so its full copy does not compete for the write lock.
        cluster.service("start", REPLICA)
        replica_down = False
    finally:
        if replica_down:
            cluster.service("start", REPLICA)
    while sender.spooled() and time.monotonic() < replay_by:
        time.sleep(2)
        sender.drain()
    mark("spool_released")
    sent = set().union(*groups.values())
    time.sleep(5)
    stored = cluster.stored(session)
    have = set(stored)
    metrics = dict(
        run_id=run_id, name=f"failover-both-loss-runbook-r{number}", spool_released_by="backup", environment="school", fault="both-loss",
        firewall_changed=False, sent=len(sent), restore_encoding="gzip-1 streamed",
        # Measured from when this harness saw the first 100 events in the backup, not from the last event the backup
        # protected (the 50 sent afterwards may or may not be in it). It is not an operational RPO bound.
        rpo_s=marks["failure_started"] - marks["backup_holds_first_batch"],
        rto_s=marks["replay_finished"] - marks["failure_started"],  # docs/SLO.md: readable and replay finished
        readable_s=marks["restored_and_readable"] - marks["failure_started"],
        missing_before_replay=len(sent - restored), missing_after_replay=len(sent - have),
        missing_by_phase={phase: len(ids - have) for phase, ids in groups.items()},
        stores_differ_by=cluster.differing, duplicate_rows=len(stored) - len(have),
        restored_to_replayed_s=marks["replay_finished"] - marks["restored_and_readable"],
        spool_pending=sender.spooled())
    misses = []
    if metrics["rpo_s"] > 60:
        misses.append("RPO > 60 s")
    if metrics["rto_s"] > 15:
        misses.append("RTO > 15 s")
    if metrics["missing_after_replay"] or metrics["duplicate_rows"]:
        misses.append("missing or duplicate events")
    if metrics["spool_pending"]:
        misses.append("spool not released")
    metrics["slo_misses"] = misses
    ids = dict(session=session, sent=sorted(sent), stored=sorted(stored),
               groups={phase: sorted(group) for phase, group in groups.items()})
    return run_id, rows, metrics, ids, timeline


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=("check", "store-off", "store-loss", "all-off", "both-loss"))
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--round", type=int, default=1)
    parser.add_argument("--repeats", type=int, default=1)
    args = parser.parse_args()
    sys.path.insert(0, str(args.config.resolve().parent.parent))
    import cs_list
    import nodes

    cluster = Cluster(args.config, args.mode, nodes, cs_list)
    paths = cluster.two_way()
    print("targets", [f"{PREFIX}-{role}" for role in ROLES], "paths", paths, flush=True)
    if args.mode == "check":
        raise SystemExit(0 if all(paths.values()) else 1)
    if not all(paths.values()):
        raise SystemExit("the stores cannot reach each other yet; nothing was changed")
    for number in range(args.round, args.round + args.repeats):
        result = (both_loss if args.mode == "both-loss" else fault_round)(cluster, number)
        school.save(ROOT / "evidence" / "school" / "resilience", result)
        print("detail", result[2].get("missing") or result[2].get("missing_by_phase"), flush=True)


if __name__ == "__main__":
    main()
