"""Where the repository is, without a hard-coded folder.

Order: the AUDITLAB_ROOT environment variable; two levels above this file when it sits in <repo>/tools/school;
otherwise the path written in repo-root.txt next to this file (the operator's work folder, outside the repository).
"""
import os
from pathlib import Path

_here = Path(__file__).resolve().parent


def find():
    if os.environ.get("AUDITLAB_ROOT"):
        return Path(os.environ["AUDITLAB_ROOT"])
    if (_here.parents[1] / "app" / "service.py").exists():
        return _here.parents[1]
    pointer = _here / "repo-root.txt"
    if pointer.exists():
        return Path(pointer.read_text("utf-8-sig").strip())
    raise SystemExit("repository not found: set AUDITLAB_ROOT or write the repository path into repo-root.txt")


ROOT = find()
