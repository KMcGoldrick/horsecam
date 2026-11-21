"""Cards whose camera isn't known.

A card can be imported as  Unknown-1, Unknown-2, …  — a camera like any other (its own
folder, row on the Cameras tab, color, scene references).  Once you know which real
camera it was, `merge` moves its photos into that camera: files are moved and renamed
to the real camera's name, the catalog is updated (horse / people / animal results and
your review decisions are kept), the horses / review / people / other_animals copies are
redone in the real camera's folders, and the unknown camera is removed.
"""
import csv
import datetime as dt
import json
import os
import re
import shutil

from . import detector
from .importer import _unique

PREFIX = "Unknown-"
_NAME = re.compile(r"^Unknown-(\d+)$")
OUTPUT_DIRS = ("horses", "review", "people", "other_animals")


def is_unknown(cam):
    return bool(_NAME.match(cam or ""))


def next_name(lib, cameras):
    """Next free Unknown-<n>, never reusing a number still on disk or in the list."""
    used = [int(m.group(1)) for c in list(cameras) + os.listdir(lib.root)
            if (m := _NAME.match(c))]
    return f"{PREFIX}{max(used, default=0) + 1}"


def create(lib, settings, name):
    os.makedirs(lib.cam_dir(name), exist_ok=True)
    lib.ensure_cam_dirs(name)
    if name not in settings["cameras"]:
        settings["cameras"].append(name)


def merge(lib, unknown, target, progress=None, stop=None, log=None):
    """Move every photo of `unknown` into `target`.  Returns stats."""
    progress = progress or (lambda done, total, msg="": None)
    log = log or (lambda msg: None)
    if not is_unknown(unknown):
        raise ValueError(f"{unknown} isn't an unknown camera.")
    detector.apply_review(lib)               # keep any sorting done in its review folders
    rows = lib.db.query("SELECT id, rel_path, fname FROM photos WHERE camera=? ORDER BY taken",
                        (unknown,))
    stamp = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
    log_path = lib.path("logs", f"merge_{stamp}_{unknown}_into_{target}.csv")
    stats = {"moved": 0, "failed": 0, "log": log_path}
    src_root = lib.cam_dir(unknown)
    with open(log_path, "w", newline="", encoding="utf-8") as lf:
        w = csv.writer(lf)
        w.writerow(["photo_id", "from", "to", "result"])
        for i, (pid, rel, fname) in enumerate(rows, 1):
            if stop is not None and stop.is_set():
                log("Stopped — run it again to move the rest.")
                break
            sub = os.path.relpath(os.path.dirname(lib.abs(rel)), src_root)
            new_name = (target + fname[len(unknown):] if fname.startswith(unknown + "_")
                        else fname)
            dst = _unique(os.path.join(lib.cam_dir(target), sub, new_name))
            new_rel = os.path.relpath(dst, lib.root)
            try:
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                os.replace(lib.abs(rel), dst)
                try:
                    lib.db.execute("UPDATE photos SET camera=?, rel_path=?, fname=? WHERE id=?",
                                   (target, new_rel, os.path.basename(dst), pid))
                except Exception:
                    os.replace(dst, lib.abs(rel))           # keep file and catalog in step
                    raise
                w.writerow([pid, rel, new_rel, "moved"])
                stats["moved"] += 1
            except Exception as e:
                w.writerow([pid, rel, new_rel, f"failed: {e}"])
                stats["failed"] += 1
            if i % 50 == 0 or i == len(rows):
                progress(i, len(rows), f"Moving {unknown} into {target}: {i:,} of {len(rows):,}")

    progress(0, 1, "Redoing horse, review, people and animal copies…")
    _redo_copies(lib, target, [r[0] for r in rows])
    if not stats["failed"] and not lib.db.scalar("SELECT COUNT(*) FROM photos WHERE camera=?",
                                                 (unknown,)):
        for d in OUTPUT_DIRS:                # copies only — the originals have moved
            shutil.rmtree(lib.cam_dir(unknown, d), ignore_errors=True)
        _remove_empty(src_root)
    return stats


def _redo_copies(lib, cam, ids):
    """Recreate the convenience copies of the moved photos in `cam`'s folders."""
    for i in range(0, len(ids), 500):
        part = ids[i:i + 500]
        marks = ",".join("?" * len(part))
        for rel, fname, status, boxes, manual, people, animals in lib.db.query(
                "SELECT p.rel_path, p.fname, d.status, d.boxes, m.horse, o.people, o.animals "
                "FROM photos p LEFT JOIN detections d ON d.photo_id=p.id "
                "LEFT JOIN manual m ON m.photo_id=p.id LEFT JOIN others o ON o.photo_id=p.id "
                f"WHERE p.id IN ({marks})", part):
            try:
                if manual == 1 or (manual is None and status == "horse"):
                    detector._copy_horse(lib, rel, fname, cam)
                elif manual is None and status == "review":
                    detector._write_review(lib, rel, fname, cam,
                                           [tuple(b[:5]) for b in json.loads(boxes or "[]")])
                if people:
                    detector._copy_to(lib, rel, fname, lib.cam_dir(cam, "people"))
                for label in json.loads(animals or "{}"):
                    detector._copy_to(lib, rel, fname, lib.cam_dir(cam, "other_animals", label))
            except Exception:
                pass                          # a missing copy never loses data


def _remove_empty(folder):
    """Delete `folder` if no files are left anywhere inside it."""
    for _, _, files in os.walk(folder):
        if [f for f in files if f.lower() != "desktop.ini"]:
            return False
    shutil.rmtree(folder, ignore_errors=True)
    return True
