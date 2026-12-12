"""Look for addresses, keys, tokens and account names in the OCR text of every image, GIF/MP4 frame and PDF page.

  python -I tools/ocr-findings.py OCR.json SUMMARY.json [PRIVATE_PROJECT_ROOT]

Prints counts and file names only, never the matched text. Masked forms (x.x, ****) are not findings.
"""
import collections
import json
import os
import re
import sys
from pathlib import Path

data = json.loads(Path(sys.argv[1]).read_text("utf-8-sig"))
if isinstance(data, dict):
    data = [data]
# Exact values from whichever private files exist (tools/secret_values.py, added 2026-12-07): API keys, SSH key,
# VPN egress, role tokens of both PKI folders, TLS keys and the public addresses in the Terraform states.
sys.path.insert(0, str(Path(__file__).resolve().parent))
import secret_values  # noqa: E402

reference_root = Path(sys.argv[3]) if len(sys.argv) > 3 else Path(__file__).resolve().parents[1]
known, sources, exact_mode = secret_values.collect(reference_root)
PATTERNS = {
    # a full dotted address that OCR could read; 172.30.x.x is the documented VPC design range
    "IPv4 not masked": re.compile(secret_values.PRIVATE_IPV4),
    "long key-like string": re.compile(r"(?<![A-Za-z0-9_-])[A-Za-z0-9_-]{60,}(?![A-Za-z0-9_-])"),
    "private key header": re.compile(r"BEGIN [A-Z ]*PRIVATE KEY"),
    "apiKey parameter": re.compile(r"apikey=\S{10,}", re.I),
    "email": re.compile(r"[\w.+-]+@(?:gmail|naver|dankook)\.\w+", re.I),
}
SPLIT_OK = {"IPv4 not masked"}  # also searched with OCR spaces and line breaks removed ("10. 0.3.7")
hits = collections.defaultdict(set)
for part in data:
    body = part.get("text") or ""
    flat = re.sub(r"\s+", "", body)
    for label, pattern in PATTERNS.items():
        if pattern.search(body) or (label in SPLIT_OK and pattern.search(flat)):
            hits[label].add(f"{part['file']} ({part['part']})")
    for label in secret_values.present(known, body):
        hits["exact secret value: " + label].add(f"{part['file']} ({part['part']})")
files = sorted({p["file"] for p in data})
summary = dict(exact_values=exact_mode, exact_sources={s["name"]: s["status"] for s in sources}, files=len(files), parts=len(data),
               parts_with_text=sum(bool((p.get("text") or "").strip()) for p in data),
               kinds={k: len([f for f in files if f.lower().endswith(k)]) for k in (".png", ".jpg", ".jpeg", ".webp", ".gif", ".mp4", ".pdf")},
               findings={label: sorted(found) for label, found in hits.items()})
Path(sys.argv[2]).write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
print(json.dumps({k: v for k, v in summary.items() if k != "findings"}, ensure_ascii=False))
for label, found in sorted(hits.items()):
    print(label, len(found), sorted(found)[:10])
print("no findings" if not hits else "")
