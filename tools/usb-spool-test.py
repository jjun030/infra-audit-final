r"""USB spool recovery test: the PC copy of the sender spool becomes unreachable, the USB copy alone is replayed.

  python tools\usb-spool-test.py --usb E:\              # E: = the USB stick (any drive letter)
  python tools\usb-spool-test.py --usb E:\ --count 500

Added 2026-12-07. Runs on this PC only, with a local store and two local collectors (experiment.Lab, loopback TLS,
throw-away tokens). No school VM, no existing spool and no existing database is touched.

  1. new folders only: <PC>\usb-test-<stamp>\spool (PC disk) and <USB>\auditlab-usb-test-<stamp> (USB)
  2. the two folders must be on different volumes; on Windows the physical disk number and bus type are recorded,
     and the test refuses to run when both are on one disk (--allow-same-device only for a rehearsal)
  3. the store gets 20 baseline events first; they must be unchanged at the end
  4. both collectors stopped: N events with unique IDs are kept in both spools (enqueue must say kept, copies 2),
     and one send attempt fails for all of them
  5. the PC spool folder is renamed to spool.moved-aside (kept, not deleted), so the PC copy cannot be opened
  6. one collector starts; the real sender CLI (app/sender.py) runs with the missing PC path and the USB mirror
  7. sent IDs vs stored IDs: total, missing, duplicates, unexpected; baseline unchanged
  8. the PC folder is put back and the CLI runs again with both copies: the store must not gain any row

Evidence: evidence/local/34-usb-spool-recovery.json and .txt (a rehearsal on one device writes
34-usb-spool-recovery-rehearsal.*). The evidence holds counts, IDs and device descriptions, never tokens.
"""
import argparse
import contextlib
import datetime as dt
import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(REPO / "app"), str(REPO / "tools")]
os.chdir(REPO)

from experiment import Lab  # noqa: E402
from sender import Sender  # noqa: E402
from service import now  # noqa: E402

LOG = []
HOME = str(Path.home())


def say(line=""):
    line = str(line).replace(HOME, "%USERPROFILE%")
    LOG.append(line)
    print(line, flush=True)


def windows_device(folder):
    """Volume and physical disk of a folder (Windows). Serial numbers are not recorded."""
    import ctypes
    from ctypes import wintypes
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    root = os.path.splitdrive(str(Path(folder).resolve()))[0] + "\\"
    info = {"root": root}
    kinds = {0: "unknown", 1: "no root", 2: "removable", 3: "fixed", 4: "network", 5: "cd-rom", 6: "ram disk"}
    info["drive_type"] = kinds.get(k32.GetDriveTypeW(root), "other")
    label, fs = ctypes.create_unicode_buffer(261), ctypes.create_unicode_buffer(261)
    if k32.GetVolumeInformationW(root, label, 261, None, None, None, fs, 261):
        info.update(label=label.value, filesystem=fs.value)
    info["size_gb"] = round(shutil.disk_usage(root).total / 1e9, 1)
    k32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD,
                                wintypes.DWORD, wintypes.HANDLE]
    k32.CreateFileW.restype = wintypes.HANDLE
    k32.DeviceIoControl.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD, wintypes.LPVOID,
                                    wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), wintypes.LPVOID]
    k32.DeviceIoControl.restype = wintypes.BOOL
    k32.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = k32.CreateFileW("\\\\.\\" + root[:2], 0, 3, None, 3, 0, None)
    if handle in (None, wintypes.HANDLE(-1).value):
        return info
    try:
        returned = wintypes.DWORD()
        number = (ctypes.c_ulong * 3)()  # STORAGE_DEVICE_NUMBER: type, disk number, partition
        if k32.DeviceIoControl(handle, 0x2D1080, None, 0, number, 12, ctypes.byref(returned), None):
            info.update(disk_number=number[1], partition=number[2])
        query = (ctypes.c_ubyte * 12)()  # STORAGE_PROPERTY_QUERY: StorageDeviceProperty, PropertyStandardQuery
        out = (ctypes.c_ubyte * 1024)()
        if k32.DeviceIoControl(handle, 0x2D1400, query, 12, out, 1024, ctypes.byref(returned), None):
            raw = bytes(out)
            buses = {1: "SCSI", 3: "ATA", 7: "USB", 8: "RAID", 10: "SAS", 11: "SATA", 12: "SD", 13: "MMC",
                     17: "NVMe", 18: "SCM", 19: "UFS"}
            info["bus"] = buses.get(int.from_bytes(raw[28:32], "little"), "other")
            info["removable_media"] = bool(raw[10])
            for key, at in (("vendor", 12), ("product", 16)):
                offset = int.from_bytes(raw[at:at + 4], "little")
                if 0 < offset < len(raw):
                    info[key] = raw[offset:].split(b"\0", 1)[0].decode("ascii", "replace").strip()
    finally:
        k32.CloseHandle(handle)
    return info


def device(folder):
    info = {"volume_id": os.stat(folder).st_dev}
    if os.name == "nt":
        try:
            info.update(windows_device(folder))
        except Exception as error:  # still decided by the volume id below
            info["windows_query_error"] = type(error).__name__
    return info


def move(source, target):
    """Rename a folder; retry briefly in case a scanner still holds a file in it (Windows)."""
    for attempt in range(20):
        try:
            return os.replace(source, target)
        except PermissionError:
            if attempt == 19:
                raise
            time.sleep(.5)


def rows(spool):
    with contextlib.closing(sqlite3.connect(f"file:{spool}?mode=ro", uri=True)) as db:
        return [r[0] for r in db.execute("SELECT id FROM pending ORDER BY id")]


def store_rows(lab, prefix):
    with contextlib.closing(sqlite3.connect(lab.db)) as db:
        found = db.execute("SELECT id, body FROM events WHERE id LIKE ?", (prefix + "%",)).fetchall()
    return {i: hashlib.sha256(bytes(b)).hexdigest() for i, b in found}, len(found)


def run_cli(config, spool, mirror):
    began = time.monotonic()
    done = subprocess.run([sys.executable, "app/sender.py", str(config), str(spool), "--mirror", str(mirror)],
                          capture_output=True, cwd=REPO)
    took = time.monotonic() - began
    text = done.stdout.decode("utf-8", "replace").strip().splitlines()
    try:
        out = json.loads(text[-1])
    except (IndexError, ValueError):
        out = {"unparsed": done.stderr.decode("utf-8", "replace")[-400:]}
    return done.returncode, out, round(took, 3)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--usb", required=True, help="a folder on the USB stick, e.g. E:\\")
    parser.add_argument("--count", type=int, default=200)
    parser.add_argument("--pc", help="PC-side parent folder (default %%LOCALAPPDATA%%\\DKU-InfraAudit)")
    parser.add_argument("--allow-same-device", action="store_true", help="rehearsal only: both folders on one disk")
    parser.add_argument("--drop-from-usb", type=int, default=0,
                        help="rehearsal only: delete N events from the USB copy first, to show the comparison catches loss")
    args = parser.parse_args()
    if args.drop_from_usb and not args.allow_same_device:
        raise SystemExit("--drop-from-usb is for a rehearsal only")
    if not Path(args.usb).is_dir():
        raise SystemExit(f"{args.usb} does not exist: check the USB drive letter in This PC (nothing was created)")
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    default_pc = Path(os.environ["LOCALAPPDATA"]) / "DKU-InfraAudit" if os.name == "nt" else Path(tempfile.gettempdir())
    pc_root = Path(args.pc or default_pc) / f"usb-test-{stamp}"
    usb_root = Path(args.usb) / f"auditlab-usb-test-{stamp}"
    pc_dir, usb_dir, lab_dir = pc_root / "spool", usb_root, pc_root / "lab"
    for folder in (pc_dir, usb_dir, lab_dir):
        folder.mkdir(parents=True, exist_ok=False)  # never reuse a folder
    pc_spool, usb_spool = pc_dir / "agent-spool.db", usb_dir / "agent-spool.db"
    rehearsal = args.allow_same_device
    result = dict(measured_utc=stamp, kind="rehearsal on one device" if rehearsal else "PC disk + USB device",
                  count=args.count, platform=sys.platform)
    say(f"usb spool recovery test {stamp} ({result['kind']})")

    # 2. Different devices.
    pc_dev, usb_dev = device(pc_dir), device(usb_dir)
    same_volume = pc_dev["volume_id"] == usb_dev["volume_id"]
    same_disk = "disk_number" in pc_dev and pc_dev.get("disk_number") == usb_dev.get("disk_number")
    result["devices"] = dict(pc=pc_dev, usb=usb_dev, same_volume=same_volume, same_physical_disk=same_disk)
    say(f"PC  spool: {pc_dir}  {json.dumps(pc_dev, ensure_ascii=False)}")
    say(f"USB spool: {usb_dir}  {json.dumps(usb_dev, ensure_ascii=False)}")
    if (same_volume or same_disk) and not rehearsal:
        say("STOP: both folders are on one disk; nothing was sent (the new empty folders are left as they are)")
        raise SystemExit(2)

    lab = Lab(lab_dir)
    try:
        lab.start("store")
        # 3. Baseline: data the store already holds must survive the test unchanged.
        tls, write = lab.tls, lab.tokens["upstream_write"]
        from service import request
        base_prefix = f"usb-base-{stamp.lower()}-"
        for i in range(20):
            event = dict(id=f"{base_prefix}{i:03d}", session="usb-test", action="test", result="ok", at=now())
            assert request(lab.urls["store"] + "/events", "POST", write, event, context=tls)[0] == 201
        baseline, _ = store_rows(lab, base_prefix)
        say(f"store baseline: {len(baseline)} events")

        # 4. Collectors stopped (never started): keep N events in both spools.
        prefix = f"usb-{stamp.lower()}-"
        sender = Sender(str(pc_spool), [lab.urls["a"], lab.urls["b"]], lab.tokens["write"], str(lab.cert),
                        retain=False, mirror=str(usb_spool))
        sent, statuses = [], {}
        for i in range(args.count):
            event = dict(id=f"{prefix}{i:05d}", session="usb-test", action="test", result="ok", at=now())
            kept = sender.enqueue(event)
            statuses[kept["status"], kept["copies"]] = statuses.get((kept["status"], kept["copies"]), 0) + 1
            sent.append(event["id"])
        attempts = sender.drain()
        held = dict(pc=len(rows(pc_spool)), usb=len(rows(usb_spool)))
        result["while_collectors_down"] = dict(
            enqueue={f"{s} copies={c}": n for (s, c), n in statuses.items()},
            send_attempt_failed=sum(not ok for ok, _ in attempts), held=held)
        say(f"collectors down: enqueue {result['while_collectors_down']['enqueue']}, "
            f"send failed {result['while_collectors_down']['send_attempt_failed']}/{args.count}, held {held}")
        (pc_root / "sent-ids.json").write_text(json.dumps(sent))

        if args.drop_from_usb:  # self-check of this script only, never in a real run
            with contextlib.closing(sqlite3.connect(usb_spool)) as db, db:
                db.execute("DELETE FROM pending WHERE id IN (SELECT id FROM pending ORDER BY id LIMIT ?)",
                           (args.drop_from_usb,))
            result["injected_loss_on_usb"] = args.drop_from_usb
            say(f"rehearsal: deleted {args.drop_from_usb} events from the USB copy")

        # 5. The PC copy becomes unreachable (renamed, kept).
        aside = pc_root / "spool.moved-aside"
        move(pc_dir, aside)
        pc_unreachable = not pc_spool.exists() and not pc_dir.exists()
        say(f"PC spool folder renamed to {aside.name}; original path exists: {not pc_unreachable}")

        # 6. One collector back; the sender CLI with the missing PC path and the USB copy.
        lab.start("a")
        config = lab_dir / "sender.json"  # throw-away loopback token; this folder is never zipped
        config.write_text(json.dumps(dict(endpoints=[lab.urls["a"], lab.urls["b"]], token=lab.tokens["write"],
                                          ca=str(lab.cert), retain=False)))
        code, out, took = run_cli(config, pc_spool, usb_spool)
        pc_recreated = pc_dir.exists()
        stored, count = store_rows(lab, prefix)
        missing = sorted(set(sent) - set(stored))
        unexpected = sorted(set(stored) - set(sent))
        result["usb_only_replay"] = dict(
            cli_exit=code, cli=out, seconds=took, pc_path_reachable_during_replay=pc_recreated,
            usb_left_after=len(rows(usb_spool)), stored=len(stored), missing=len(missing),
            duplicates=count - len(stored), unexpected=len(unexpected), missing_ids=missing[:20])
        say(f"USB-only replay: CLI exit {code} in {took}s, {json.dumps(out)}")
        say(f"  sent {len(sent)}, stored {len(stored)}, missing {len(missing)}, duplicates {count - len(stored)}, "
            f"unexpected {len(unexpected)}; PC path recreated during replay: {pc_recreated}")

        # 8. PC copy back: everything in it was already delivered; the store must not gain any row.
        move(aside, pc_dir)
        pc_back = len(rows(pc_spool))
        code2, out2, took2 = run_cli(config, pc_spool, usb_spool)
        stored2, count2 = store_rows(lab, prefix)
        result["pc_copy_returned"] = dict(pc_rows_when_returned=pc_back, cli_exit=code2, cli=out2, seconds=took2,
                                          stored=len(stored2), store_rows_added=count2 - count,
                                          spools_left=dict(pc=len(rows(pc_spool)), usb=len(rows(usb_spool))))
        say(f"PC copy returned with {pc_back} events: CLI exit {code2}, store rows added {count2 - count}")
        after_base, _ = store_rows(lab, base_prefix)
        result["baseline_unchanged"] = after_base == baseline
        say(f"store baseline unchanged: {after_base == baseline} ({len(after_base)} events)")
    finally:
        lab.close()

    passed = (statuses == {("kept", 2): args.count} and pc_unreachable and not pc_recreated and code == 0
              and len(stored) == args.count and not missing and not unexpected and count == len(stored)
              and result["usb_only_replay"]["usb_left_after"] == 0 and code2 == 0 and count2 == count
              and result["baseline_unchanged"])
    result["result"] = "PASS" if passed else "FAIL"
    result["scope"] = dict(
        tested="the PC copy of the spool could not be opened (folder renamed) while both collectors had been down; "
               "the USB copy alone was replayed by the real sender CLI to a local store",
        not_tested=["a real disk failure or a PC that does not boot", "pulling the USB stick out while writing",
                    "power loss", "the school VMs or the school network", "the agent on a second machine"])
    say(f"RESULT {result['result']}")
    name = "34-usb-spool-recovery" + ("-rehearsal" if rehearsal else "") + ("-injected-loss" if args.drop_from_usb else "")
    (REPO / "evidence" / "local" / f"{name}.json").write_text(
        json.dumps(result, indent=1, ensure_ascii=False).replace(HOME.replace("\\", "\\\\"), "%USERPROFILE%"),
        encoding="utf-8")
    (REPO / "evidence" / "local" / f"{name}.txt").write_text("\n".join(LOG) + "\n", encoding="utf-8")
    say(f"evidence: evidence/local/{name}.json, .txt; test folders kept: {pc_root}, {usb_root}")
    raise SystemExit(0 if passed else 1)


if __name__ == "__main__":
    main()
