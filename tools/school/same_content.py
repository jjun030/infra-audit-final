"""PDF and Markdown inside the ZIP must carry the same content: compare all numbers and all Korean text.

  python -I same_content.py ZIP OUTDIR
"""
import collections
import re
import subprocess
import sys
import zipfile
from pathlib import Path

PDFTOTEXT = r"C:\Program Files\Git\ucrt64\bin\pdftotext.exe"
out = Path(sys.argv[2])
out.mkdir(parents=True, exist_ok=True)
with zipfile.ZipFile(sys.argv[1]) as z:
    pdf_bytes = z.read(next(n for n in z.namelist() if n.endswith("docs/REPORT.pdf")))
    md = z.read(next(n for n in z.namelist() if n.endswith("docs/REPORT.md"))).decode("utf-8")
(out / "compare.pdf").write_bytes(pdf_bytes)
pdf = subprocess.run([PDFTOTEXT, "-raw", "-enc", "UTF-8", str(out / "compare.pdf"), "-"],
                     capture_output=True, check=True).stdout.decode("utf-8", "replace")

plain = re.sub(r"!\[([^\]]*)\]\([^)]+\)", r"\1", md)
plain = re.sub(r"(?m)^#+ |^- |^\d+\. |<!--.*?-->|\*\*|`", "", plain)
plain = "\n".join(line for line in plain.split("\n") if not re.fullmatch(r"\|(-+:?\|)+", line.replace(":|", "|")))

hangul = lambda text: collections.Counter(re.findall("[\uac00-\ud7a3]", text))
missing_text = hangul(plain) - hangul(pdf)
digits = lambda text: collections.Counter(re.findall(r"\d", text))
missing_digits = digits(plain) - digits(pdf)
cells = {c.strip() for line in plain.split("\n") if line.startswith("|") for c in line[1:-1].split("|") if re.search(r"\d", c)}
squeeze = lambda text: re.sub(r"\s+", "", text)
flat = squeeze(pdf)
lost = sorted(c for c in cells if squeeze(c) not in flat)
print("korean syllables", sum(hangul(plain).values()), "missing in pdf", sum(missing_text.values()))
print("digits", sum(digits(plain).values()), "missing in pdf", sum(missing_digits.values()))
print("numeric table cells", len(cells), "not found verbatim", len(lost), lost[:15])
print("replacement chars in pdf text", pdf.count("\ufffd"))
raise SystemExit(int(bool(sum(missing_text.values()) or sum(missing_digits.values()) or lost)))
