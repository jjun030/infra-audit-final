"""OCR every image, GIF/MP4 frame and PDF page of a folder (cross-platform counterpart of ocr-scan.ps1).

  python -I tools/ocr-scan.py FOLDER OUT.json

Needs tesseract (eng+kor) and pdftoppm (poppler) on PATH, and Pillow. MP4 decoding requires ffmpeg on PATH. Writes [{"file", "part", "text"}] in the
format tools/ocr-findings.py reads, plus a list of parts that could not be read. Prints counts only, never text.
"""
import concurrent.futures
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from PIL import Image, ImageSequence

folder, out = Path(sys.argv[1]).resolve(), Path(sys.argv[2])
KINDS = (".png", ".jpg", ".jpeg", ".gif", ".mp4", ".pdf")
SKIP = {"__pycache__", ".git", ".terraform", ".work"}


def ocr(path):
    done = subprocess.run(["tesseract", str(path), "stdout", "-l", "eng+kor"], capture_output=True, timeout=300)
    if done.returncode:
        raise RuntimeError(done.stderr.decode(errors="replace")[-200:])
    return done.stdout.decode("utf-8", "replace")


def parts(path, scratch):
    """(part label, image file) for each page or frame."""
    kind = path.suffix.lower()
    if kind == ".pdf":
        prefix = scratch / "page"
        subprocess.run(["pdftoppm", "-r", "150", "-png", str(path), str(prefix)], check=True, capture_output=True)
        pages = sorted(scratch.glob("page-*.png"))
        return [(f"page {i}/{len(pages)}", p) for i, p in enumerate(pages, 1)]
    if kind == ".mp4":
        subprocess.run(
            ["ffmpeg", "-v", "error", "-nostdin", "-i", str(path), "-map", "0:v:0",
             "-fps_mode", "passthrough", str(scratch / "frame-%08d.png")],
            check=True, capture_output=True,
        )
        frames = sorted(scratch.glob("frame-*.png"))
        if not frames:
            raise ValueError("no video frames decoded")
        return [(f"frame {i}/{len(frames)}", frame) for i, frame in enumerate(frames, 1)]
    if kind == ".gif":
        frames = []
        with Image.open(path) as gif:
            for i, frame in enumerate(ImageSequence.Iterator(gif), 1):
                target = scratch / f"frame-{i:04d}.png"
                frame.convert("RGB").save(target)
                frames.append(target)
        return [(f"frame {i}/{len(frames)}", f) for i, f in enumerate(frames, 1)]
    return [("image", path)]


def scan(path):
    rel = path.relative_to(folder).as_posix()
    rows, failed = [], []
    with tempfile.TemporaryDirectory() as scratch:
        try:
            items = parts(path, Path(scratch))
        except Exception as error:  # noqa: BLE001 - recorded, never hidden
            return rows, [dict(file=rel, part="whole file", error=type(error).__name__)]
        for label, image in items:
            try:
                rows.append(dict(file=rel, part=label, text=ocr(image)))
            except Exception as error:  # noqa: BLE001
                failed.append(dict(file=rel, part=label, error=type(error).__name__))
    return rows, failed


files = sorted(p for p in folder.rglob("*") if p.is_file() and p.suffix.lower() in KINDS
               and not SKIP & set(p.relative_to(folder).parts))
rows, failed = [], []
with concurrent.futures.ThreadPoolExecutor(os.cpu_count() or 4) as pool:
    for got, bad in pool.map(scan, files):
        rows += got
        failed += bad
rows.sort(key=lambda r: (r["file"], r["part"]))
out.write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
(out.with_suffix(".failed.json")).write_text(json.dumps(failed, ensure_ascii=False, indent=1), encoding="utf-8")
kinds = {}
for p in files:
    kinds[p.suffix.lower()] = kinds.get(p.suffix.lower(), 0) + 1
print(json.dumps(dict(files=len(files), kinds=kinds, parts=len(rows), failed=len(failed))))
