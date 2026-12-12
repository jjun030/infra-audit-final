r"""Share gate: make terminal output safe to paste into an AI chat, a report or a screenshot (2026-12-09).

The final-ZIP scan (tools/school/package.py) finds secrets after the fact. This tool works one step earlier: the
text that is about to be shared is filtered on the operator's PC first, and only the filtered copy is shown.

  python tools\share_safe.py run --out share\plan.txt -- python tools\school\tf_vpc.py plan
        run the command here, show and save ONLY the filtered output (exit code = the command's, 3 = refused)
  python tools\share_safe.py filter IN.txt --out share\in.txt     filter an existing log
  python tools\share_safe.py status IN.json --allow name,status,code,count --out share\s.json
        keep only the listed fields of a JSON status (everything else is dropped, not masked)
  python tools\share_safe.py check FILE...                        exit 1 if a file still holds a secret
  --root WORK (before the mode): read the Terraform states of the work folder, not of this copy (2026-12-09: a
  copy unpacked from the ZIP has no state, so the gate found 16 of 18 sources there)

What is protected automatically
  - exact values: every real value tools/secret_values.py can read on this PC (API key and secret, VPC tokens,
    SSH key bodies, VPN egress address, VM public addresses) is replaced by [MASKED:<label>]
  - shapes, even for values this PC does not hold: private key blocks (whole block), 86-char CloudStack key shape,
    hex/urlsafe runs of 40+ characters (32-hex event IDs stay), Bearer tokens, apikey=/signature=/secretkey= in URLs, key = "..."
    assignments in tfvars style, ssh-ed25519/ssh-rsa bodies, IPv4 addresses outside 127.0.0.0/8 and the 172.30
    design range (shown as a.b.x.x)
  - commands that print credentials are refused in run mode and by capture-stage.py: reading tfvars, tokens.json,
    *.key/*.pem, .ssh, terraform output/show/state pull/console, env/set dumps, CloudStack key listing
What a person still has to check
  - a screenshot of any window other than this filtered output (browser consoles, the CloudStack UI, editors)
  - values split over lines or reformatted by the program beyond the shapes above
  - meaning: a masked line can still reveal something by context (which account, which host name)
The tool prints labels and counts only, never a value. AUDITLAB_PRIVATE_DIR / AUDITLAB_HOME point at fake values
in tests (tests/test_share_safe.py).
"""
import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))
import secret_values  # noqa: E402

# Commands whose normal output is a credential. Matched against the joined command line, case-insensitive.
REFUSED = [
    (r"\.tfvars\b", "reads a tfvars file"),
    (r"tokens\.json\b", "reads the token file"),
    (r"\.(key|pem|ppk)\b", "reads a key file"),
    (r"(^|[\\/\s])\.ssh([\\/\s]|$)|auditlab_ed25519(?!\.pub)", "reads the SSH key folder"),
    (r"\bterraform(\.exe)?\s+(output|show|console)\b|\bterraform(\.exe)?\s+state\s+(pull|show)\b", "prints Terraform state or outputs"),
    (r"\.tfstate\b", "reads Terraform state"),
    (r"\b(listapikeys|getuserkeys|registeruserkeys|getuser)\b", "lists or creates CloudStack keys"),
    (r"^\s*(env|set|printenv)\s*$|\bget-childitem\s+env:|\bgci\s+env:|\bdir\s+env:", "dumps environment variables"),
    (r"\bsecret\.tfvars|\bDKU-InfraAudit\b", "reads the private folder"),
]

SHAPES = [
    ("Windows user", re.compile(r"(?i)([A-Z]:[\\/]+Users[\\/]+)(?!\[|[*%$<])[^\\/:*?\"<>|\r\n]+")),
    ("private key block", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(-----END [A-Z ]*PRIVATE KEY-----|\Z)", re.S)),
    ("bearer token", re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._~+/=-]{8,}")),
    ("url secret", re.compile(r"(?i)((?:apikey|api_key|signature|secretkey|secret_key|token)=)[^&\s\"']+")),
    ("assignment", re.compile(r"(?im)^(\s*(?:api_key|secret_key|[\w-]*token|password|private_key)\s*[=:]\s*\"?)[^\"\r\n]+")),
    ("ssh public body", re.compile(r"(ssh-(?:ed25519|rsa)\s+)[A-Za-z0-9+/=]{20,}")),
    ("86-char key shape", re.compile(r"(?<![A-Za-z0-9_+/=-])[A-Za-z0-9_-]{86}(?![A-Za-z0-9_+/=-])")),
    ("long token", re.compile(r"(?<![A-Za-z0-9_+/=-])(?=[A-Za-z0-9_-]*\d)(?=[A-Za-z0-9_-]*[A-Za-z])[A-Za-z0-9_-]{40,}(?![A-Za-z0-9_+/=-])")),
]
IPV4 = re.compile(r"(?<![\d.])(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})(?![\d.])")
# Hashes are evidence (file and plan hashes), not secrets: a 64-hex run next to sha256 / hash / a file name stays.
HASH_CONTEXT = re.compile(r"(?i)(sha-?256|sha256sum|hash|digest|verified)[^\n]{0,80}$")
# Not secrets: CloudStack resource UUIDs (offering, template, network IDs) and this project's run IDs.
NOT_TOKEN = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}|\d{8}T\d{6,12}Z-[\w-]+"
                       r"|[a-z0-9]+(?:-[a-z0-9]+){2,}")  # lower-case word chains such as role-check-...-write


def refused(command):
    line = " ".join(command)
    for pattern, why in REFUSED:
        if re.search(pattern, line, re.I):
            return why
    return None


class Gate:
    def __init__(self, root=ROOT, base=None, home=None):
        self.values, self.sources, self.mode = secret_values.collect(root, base, home)
        self.counts = {}

    def _count(self, label, n=1):
        if n:
            self.counts[label] = self.counts.get(label, 0) + n

    def filter(self, text):
        # Exact values first, longest first, so a value that contains another is masked whole.
        for label, value in sorted(self.values.items(), key=lambda kv: -len(kv[1])):
            if value and value in text:
                self._count("exact: " + label, text.count(value))
                text = text.replace(value, f"[MASKED:{label}]")
        for label, pattern in SHAPES:
            def mask(m, label=label):
                if label == "long token" and NOT_TOKEN.fullmatch(m.group(0)):
                    return m.group(0)
                if label == "long token" and re.fullmatch(r"[0-9a-f]{64}|[0-9a-f]{40}", m.group(0)):
                    before = m.string[max(0, m.start() - 80):m.start()]
                    if HASH_CONTEXT.search(before):
                        return m.group(0)
                self._count("shape: " + label)
                keep = m.group(1) if m.lastindex and label not in ("private key block",) else ""
                return keep + f"[MASKED:{label}]"
            text = pattern.sub(mask, text)

        def ip(m):
            a, b = int(m.group(1)), int(m.group(2))
            if a == 127 or (a == 172 and b == 30) or a == 0 or any(int(g) > 255 for g in m.groups()):
                return m.group(0)
            self._count("shape: IPv4 address")
            return f"{a}.{b}.x.x"
        return IPV4.sub(ip, text)

    def leftover(self, text):
        """Labels of exact values or shapes still present (for check mode); never the values."""
        hits = [("exact: " + l) for l in secret_values.present(self.values, text)]
        for label, pattern in SHAPES:
            for m in pattern.finditer(text):
                body = m.group(0)[len(m.group(1)):] if m.lastindex and label != "private key block" else m.group(0)
                if "[MASKED:" in body or (label == "long token" and (re.fullmatch(r"[0-9a-f]{64}|[0-9a-f]{40}", body)
                                                                   or NOT_TOKEN.fullmatch(body))):
                    continue
                hits.append("shape: " + label)
        return sorted(set(hits))


def summary(gate):
    return {"exact_values": secret_values.describe(gate.sources, gate.mode), "masked": dict(sorted(gate.counts.items()))}


def write(out, text):
    if out:
        Path(out).parent.mkdir(parents=True, exist_ok=True)
        Path(out).write_text(text, "utf-8")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--root", type=Path, default=ROOT,
                        help="folder whose terraform/*/terraform.tfstate holds the VM addresses (the work folder; "
                             "default: this copy)")
    sub = parser.add_subparsers(dest="mode", required=True)
    p = sub.add_parser("run")
    p.add_argument("--out")
    p.add_argument("command", nargs=argparse.REMAINDER)
    p = sub.add_parser("filter")
    p.add_argument("input")
    p.add_argument("--out")
    p = sub.add_parser("status")
    p.add_argument("input")
    p.add_argument("--allow", required=True)
    p.add_argument("--out")
    p = sub.add_parser("check")
    p.add_argument("files", nargs="+")
    args = parser.parse_args(argv)
    gate = Gate(root=args.root)

    if args.mode == "run":
        command = args.command[1:] if args.command[:1] == ["--"] else args.command
        if not command:
            parser.error("run needs a command after --")
        why = refused(command)
        if why:
            print(json.dumps({"refused": why, "note": "credential screens are not shared or captured; run it privately"}))
            return 3
        env = dict(os.environ, PYTHONIOENCODING="utf-8")
        done = subprocess.run(command, capture_output=True, env=env)
        raw = (done.stdout + done.stderr).decode("utf-8", "replace")
        safe = gate.filter(raw)
        del raw
        write(args.out, safe)
        sys.stdout.write(safe if safe.endswith("\n") or not safe else safe + "\n")
        print("share-safe:", json.dumps(summary(gate), ensure_ascii=False), file=sys.stderr)
        return done.returncode
    if args.mode == "filter":
        safe = gate.filter(Path(args.input).read_text("utf-8", "replace"))
        write(args.out, safe)
        if not args.out:
            sys.stdout.write(safe)
        print("share-safe:", json.dumps(summary(gate), ensure_ascii=False), file=sys.stderr)
        return 0
    if args.mode == "status":
        allow = {k.strip() for k in args.allow.split(",") if k.strip()}

        def keep(value):
            if isinstance(value, dict):
                kept = {k: keep(v) for k, v in value.items() if k in allow}
                gate._count("dropped field", len(value) - len(kept))
                return kept
            if isinstance(value, list):
                return [keep(v) for v in value]
            return json.loads(gate.filter(json.dumps(value, ensure_ascii=False)))
        safe = json.dumps(keep(json.loads(Path(args.input).read_text("utf-8-sig"))), ensure_ascii=False, indent=1)
        write(args.out, safe + "\n")
        if not args.out:
            print(safe)
        print("share-safe:", json.dumps(summary(gate), ensure_ascii=False), file=sys.stderr)
        return 0
    bad = 0
    for name in args.files:
        hits = gate.leftover(Path(name).read_text("utf-8", "replace"))
        print(("LEFT " if hits else "clean ") + Path(name).name + (" " + ", ".join(hits) if hits else ""))
        bad += bool(hits)
    print("exact values:", secret_values.describe(gate.sources, gate.mode))
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
