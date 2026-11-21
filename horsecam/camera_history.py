"""Camera names and replacements.

Camera folders are named  <designator>-<descriptor>-<last 4 of serial>,
e.g. 3E-Seep&Dig-GTMD: site/well 3E, a seep-and-dig site, camera serial …GTMD.
The serial is the only record of which physical camera took a photo (the
photos carry no ID), so a replacement camera gets its own folder and the old
one is marked as replaced.  Saved as camera_history.json in the study folder:
    {"replaced": {"2D-ibis-RJOG": {"on": "2026-11-21", "by": "2D-ibis-J24F"}}}
"""
import json
import os
import re

FILE_NAME = "camera_history.json"
_NAME = re.compile(r"^([0-9]+[A-Za-z]*)-(.+)-([A-Za-z0-9]{4})$")


def parse(name):
    """(designator, descriptor, serial4) or None if the name doesn't follow the pattern."""
    m = _NAME.match(name)
    return m.groups() if m else None


def load(lib):
    try:
        with open(lib.path(FILE_NAME), "r", encoding="utf-8") as f:
            rec = json.load(f)
    except (OSError, ValueError):
        rec = {}
    rec.setdefault("replaced", {})
    return rec


def _save(lib, rec):
    tmp = lib.path(FILE_NAME + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(rec, f, indent=2)
    os.replace(tmp, lib.path(FILE_NAME))


def replacement_name(old, serial):
    """'2D-ibis-RJOG', 'J24F' -> '2D-ibis-J24F'."""
    p = parse(old)
    if not p:
        raise ValueError(f"'{old}' isn't named designator-descriptor-serial, so the new "
                         "name can't be worked out.")
    if not re.fullmatch(r"[A-Za-z0-9]{4}", serial):
        raise ValueError("Enter the last 4 letters/digits of the new camera's serial number.")
    return f"{p[0]}-{p[1]}-{serial.upper()}"


def replace(lib, rec, old, serial, on):
    """Record that `old` was swapped for the camera with `serial` on date `on`
    (YYYY-MM-DD).  Creates the new camera folder; returns its name."""
    new = replacement_name(old, serial)
    if new == old:
        raise ValueError("That's the same serial as the camera being replaced.")
    if os.path.exists(lib.cam_dir(new)) and os.listdir(lib.cam_dir(new)):
        raise ValueError(f"A folder called {new} already exists and isn't empty.")
    os.makedirs(lib.cam_dir(new), exist_ok=True)
    lib.ensure_cam_dirs(new)
    rec["replaced"][old] = {"on": on, "by": new}
    _save(lib, rec)
    return new


def is_replaced(rec, cam):
    return cam in rec.get("replaced", {})


def active(rec, cameras):
    """Cameras still out in the field (not replaced)."""
    return [c for c in cameras if not is_replaced(rec, c)]


def current(rec, cam):
    """Follow replacements to the camera now at the same site."""
    seen = set()
    while is_replaced(rec, cam) and cam not in seen:
        seen.add(cam)
        cam = rec["replaced"][cam]["by"]
    return cam


def previous(rec, cam):
    """The camera that `cam` replaced, and the swap date, or (None, None)."""
    for old, r in rec.get("replaced", {}).items():
        if r["by"] == cam:
            return old, r["on"]
    return None, None


def status(rec, cam):
    """'replaced', 'unknown' (a card whose camera isn't known yet) or 'in-use'."""
    if is_replaced(rec, cam):
        return "replaced"
    return "unknown" if re.fullmatch(r"Unknown-\d+", cam) else "in-use"


def swap_text(rec, cam):
    """Longer description of a replacement, or '' if `cam` wasn't part of one."""
    r = rec.get("replaced", {}).get(cam)
    if r:
        return f"replaced {r['on']} by {r['by']}"
    old, on = previous(rec, cam)
    return f"in the field since {on}, replacing {old}" if old else ""
