r"""Package the submission, then reopen the ZIP and verify it from its own bytes.

  python -I package.py ROOT SCRATCH                  # build, verify, then write ROOT/<name>.zip
  python -I package.py ROOT SCRATCH --verify FILE.zip  # verify an existing ZIP only (nothing is written)

The exact-value check reads whichever private files exist (%LOCALAPPDATA%\DKU-InfraAudit, ~/.ssh/auditlab_ed25519,
the Terraform states) through tools/secret_values.py and prints "exact values: full", "partial (...; missing: ...)"
or "none" with one line per source, so a gap is visible. Values are never printed.
"""
import argparse
import datetime as dt
import hashlib
import io
import tempfile
import json
import os
import re
import sys
import zipfile
from pathlib import Path

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("root", type=Path)
parser.add_argument("scratch", type=Path)
parser.add_argument("--verify", type=Path)
parser.add_argument("--require-exact", action="store_true", help="require full current VPC reference coverage; write a hash-bound receipt in SCRATCH")
args = parser.parse_args()
if args.require_exact and not args.verify:
    parser.error("--require-exact requires --verify ZIP")
root, scratch = args.root, args.scratch
scratch.mkdir(parents=True, exist_ok=True)
verify_only = args.verify
STUDENT_ID = "32222197"
archive_prefix = f"{STUDENT_ID}/"
target = root / f"{STUDENT_ID}_서준영_최종과제.zip"
temporary = scratch / "submission.zip"

SKIP_DIRS = {".work", ".terraform", "__pycache__", ".git", ".kube", ".ssh", "node_modules"}
SKIP = re.compile(r"\.tfstate|\.tfplan|\.tfvars$|\.tfvars\.json$|\.pem$|\.key$|\.zip$|\.exe$|\.db($|-)|^\.env|^START\.cmd$|^kubeconfig(?:\..+)?$|^id_(?:rsa|ed25519|ecdsa|dsa)$", re.I)
count = 0
if verify_only:
    temporary = Path(verify_only)
else:
    with zipfile.ZipFile(temporary, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for folder, dirs, files in os.walk(root):
            dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS)
            for name in sorted(files):
                if not SKIP.search(name):
                    path = Path(folder) / name
                    archive.write(path, archive_prefix + path.relative_to(root).as_posix())
                    count += 1

archive_bytes = temporary.read_bytes()
digest = hashlib.sha256(archive_bytes).hexdigest()
z = zipfile.ZipFile(io.BytesIO(archive_bytes))
for name in z.namelist():
    if not name.startswith(archive_prefix) or "\\" in name or ".." in name.split("/"):
        raise SystemExit(f"every submission entry must be under {archive_prefix}")
names = [item.filename[len(archive_prefix):] for item in z.infolist() if not item.is_dir()]
blob = {name: z.read(archive_prefix + name) for name in names}
problems = []
assert z.testzip() is None

required = ("README.md ai-log.md THIRD_PARTY.md docs/REPORT.md docs/REPORT.pdf docs/SLO.md docs/REQUIREMENTS-CHECK.md "
            "docs/VERIFY-CHECKLIST.md app/service.py app/sender.py app/dashboard.html "
            "terraform/school/main.tf terraform/school/variables.tf terraform/school/outputs.tf "
            "terraform/school/terraform.tfvars.example terraform/school/.terraform.lock.hcl tools/plan-policy.py "
            "terraform/vpc/main.tf terraform/vpc/variables.tf terraform/vpc/outputs.tf terraform/vpc/terraform.tfvars.example "
            "tools/plan-policy-vpc.py tools/school-experiment.py tests/test_durability.py tests/test_replication.py "
            "tools/school-failover.py app/backup.py evidence/school/27_demo_failover.mp4 "
            "terraform/loadgen/main.tf tools/school/deploy.py scenarios/S1-collector-failure.md "
            "scenarios/S2-tenfold-load.md docs/diagrams/architecture.svg").split()
problems += [("missing", n) for n in required if n not in blob]
problems += [("banned file", n) for n in names if SKIP.search(Path(n).name) or SKIP_DIRS.intersection(Path(n).parts[:-1])]

# Relative links and images must resolve inside the ZIP.
links = 0
for n in names:
    if n.endswith(".md") and "template" not in n:
        for link in re.findall(r"\]\(([^)#\s]+)\)", blob[n].decode("utf-8")):
            if link.startswith("http"):
                continue
            links += 1
            resolved = os.path.normpath(os.path.join(os.path.dirname(n), link)).replace("\\", "/")
            if resolved not in blob:
                problems.append(("broken link", f"{n}: {link}"))

# Exact secret values, then shapes. Only labels and file names are printed.
# Exact secret values from whichever private files exist (tools/secret_values.py), then shapes.
# Only labels, file names and counts are printed.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import secret_values  # noqa: E402

needles, sources, exact_mode = secret_values.collect(root)
shapes = {
    "private key block": rb"-----BEGIN (?:EC |RSA |OPENSSH |ENCRYPTED )?PRIVATE KEY-----\r?\n[A-Za-z0-9+/]",
    "86-char key shape": rb"(?<![A-Za-z0-9_+/=-])[A-Za-z0-9_-]{86}(?![A-Za-z0-9_+/=-])",
    "private IPv4": secret_values.PRIVATE_IPV4.encode("ascii"),
    "email": rb"(?<![\w.])[\w.+-]+@(?:gmail|naver|dankook)\.[\w.]+",
}
for n, data in blob.items():
    for label in secret_values.present(needles, data):
        problems.append(("secret value: " + label, n))
    if not n.lower().endswith((".png", ".jpg", ".pdf", ".gif", ".mp4")):
        for label, pattern in shapes.items():
            if re.search(pattern, data):
                problems.append(("pattern: " + label, n))

# Numbers: raw metrics inside the ZIP against their own IDs, and against the report table.
report = blob.get("docs/EXPERIMENT-DETAIL.md", blob.get("docs/REPORT.md", b"")).decode("utf-8")
runs = 0
for n in names:
    if not re.fullmatch(r"evidence/school/(raw|followup|resilience|vpc)/[^/]+/metrics\.json", n):
        continue
    runs += 1
    m, ids = json.loads(blob[n]), json.loads(blob[n.replace("metrics.json", "ids.json")])
    sent = set(ids["sent"]) if "sent" in ids else {i for g in ids["groups"].values() for i in g["sent"]}
    if len(sent - set(ids["stored"] if "stored" in ids else ids["found"]["primary"])) != m["missing_after_replay"]:
        problems.append(("ids differ", n))
    clock = f"{m['run_id'][9:11]}:{m['run_id'][11:13]}:{m['run_id'][13:15]}"
    cells = [f"|{clock}|{m['name']}|"]
    if "avg_rps" in m:
        dup = m["duplicate_rows"] if not isinstance(m["duplicate_rows"], dict) else sum(m["duplicate_rows"].values())
        cells = [f"|{clock}|{m['name']}|{m['avg_rps']:.1f}|{m['p95_ms']:.0f}|{m['error_percent']:.2f}|"
                 f"{m['missing_after_replay']}|{dup}|"]
    if cells[0] not in report:
        problems.append(("report row differs from raw", n))

print("files", count or len(names), "links", links, "raw runs checked", runs, "secret needles", len(needles),
      "| patterns:", len(shapes))
print("exact values:", secret_values.describe(sources, exact_mode))
for item in sources:
    print(f"  source {item['name']}: {item['status']}" + (f", {item['values']} values" if item["status"] == "read" else ""))
for label in sorted({p[0] for p in problems}):
    hits = sorted({p[1] for p in problems if p[0] == label})
    print("PROBLEM", label, len(hits), hits[:12])
z.close()
if args.require_exact:
    status = "findings" if problems else ("pass" if exact_mode == "full" else "incomplete")
    receipt = dict(checked_utc=dt.datetime.now(dt.timezone.utc).isoformat(), zip_sha256=digest,
                   scope="ZIP member bytes; visible image/video/PDF text requires separate OCR", status=status,
                   exact_values=exact_mode, file_count=len(names), finding_count=len(problems),
                   sources=[{"status": item["status"], "count": item["values"]} for item in sources])
    path = scratch / f"PC-CHECK-{digest}.json"
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=scratch, delete=False) as handle:
        json.dump(receipt, handle, indent=2)
        receipt_tmp = handle.name
    os.replace(receipt_tmp, path)
    print("PC-CHECK", status, digest)
    if status == "incomplete":
        raise SystemExit(2)
if problems:
    raise SystemExit(1)
if verify_only:
    print("verified", temporary, digest)
    raise SystemExit(0)
target.write_bytes(archive_bytes)
print("verified and written", target.stat().st_size, hashlib.sha256(target.read_bytes()).hexdigest())
