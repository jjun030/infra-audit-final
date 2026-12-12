"""Record one console window (never the desktop) as an animated GIF, at real speed.

  python -I record_window.py TITLE DONE_FILE OUTPUT.gif
"""
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from PIL import Image

work = Path(__file__).resolve().parent
title, done, output = sys.argv[1], Path(sys.argv[2]), Path(sys.argv[3])
frames, stamps = [], []
with tempfile.TemporaryDirectory() as folder:
    began, tail = time.monotonic(), None
    while time.monotonic() - began < 150:
        path = Path(folder) / f"{len(frames)}.png"
        tick = time.monotonic()
        shot = subprocess.run([sys.executable, "-I", str(work / "capture_window.py"), title, str(path)],
                              capture_output=True)
        if shot.returncode == 0:
            with Image.open(path) as image:
                if image.width > 600 and (not frames or image.size == frames[0].size):
                    frames.append(image.convert("P", palette=Image.Palette.ADAPTIVE, colors=32))
                    stamps.append(tick)
        if done.exists():
            if tail is None:
                tail = time.monotonic() + 2
            elif time.monotonic() > tail:
                break
        time.sleep(max(0, .7 - (time.monotonic() - tick)))
if not frames:
    raise SystemExit("no frames")
durations = [max(100, int((b - a) * 1000)) for a, b in zip(stamps, stamps[1:])] + [5000]
frames[0].save(output, save_all=True, append_images=frames[1:], duration=durations, loop=0, optimize=False)
frames[-1].convert("RGB").save(output.with_suffix(".png"))
print("frames", len(frames), "seconds", round(sum(durations) / 1000, 1), "bytes", output.stat().st_size)
