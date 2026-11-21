"""Camera locations, read from a Google Earth KMZ/KML file.

Trail-cam photos carry no GPS, so locations come from a map file instead.
Each placemark's code is the last word of its name ("Well 3E" -> "3E") and
each camera's code is the start of its folder name ("3E-Seep&Dig-GTMD" ->
"3E").  A camera takes the location of the placemark with the same code.

Saved as camera_locations.json in the study folder so the library stays
self-contained:
    {"source": "<kmz path>", "loaded": "<iso time>",
     "points":  [{"name": "Well 3E", "lat": .., "lon": ..}, ...],
     "cameras": {"3E-Seep&Dig-GTMD": {"name": "Well 3E", "lat": .., "lon": ..}}}
"""
import datetime as dt
import json
import os
import re
import xml.etree.ElementTree as ET
import zipfile

FILE_NAME = "camera_locations.json"
_KML_NS = "{http://www.opengis.net/kml/2.2}"


def read_points(path):
    """[{name, lat, lon}] for every point placemark in a .kmz or .kml file."""
    if path.lower().endswith(".kmz"):
        with zipfile.ZipFile(path) as z:
            kml = next((n for n in z.namelist() if n.lower().endswith(".kml")), None)
            if not kml:
                raise ValueError("No .kml file inside the KMZ.")
            data = z.read(kml)
    else:
        with open(path, "rb") as f:
            data = f.read()
    root = ET.fromstring(data)
    out = []
    for pm in root.iter(_KML_NS + "Placemark"):
        name = (pm.findtext(_KML_NS + "name") or "").strip()
        coords = pm.findtext(f"{_KML_NS}Point/{_KML_NS}coordinates")
        if not name or not coords:
            continue
        lon, lat = (float(v) for v in coords.strip().split(",")[:2])
        out.append(dict(name=name, lat=lat, lon=lon))
    return out


def camera_code(camera):
    """'3E-Seep&Dig-GTMD' -> '3E'."""
    m = re.match(r"\s*([0-9]+[A-Za-z]*)", camera)
    return m.group(1).upper() if m else camera.strip().upper()


def point_code(name):
    """'Well 3E' -> '3E'."""
    return name.split()[-1].upper() if name.split() else ""


def match(cameras, points):
    """{camera: point} for cameras whose code (or full name) matches a placemark."""
    by_code = {point_code(p["name"]): p for p in points}
    by_name = {p["name"].upper(): p for p in points}
    out = {}
    for cam in cameras:
        p = by_name.get(cam.upper()) or by_code.get(camera_code(cam))
        if p:
            out[cam] = p
    return out


def load(lib, cameras=None):
    """The saved locations, or an empty record if none have been loaded.
    With `cameras`, placemarks are matched again so a camera added since the
    KMZ was loaded (e.g. a replacement at the same well) gets its location."""
    try:
        with open(lib.path(FILE_NAME), "r", encoding="utf-8") as f:
            rec = json.load(f)
    except (OSError, ValueError):
        return {"source": "", "loaded": "", "points": [], "cameras": {}}
    if cameras is not None and rec.get("points"):
        rec["cameras"] = match(cameras, rec["points"])
    return rec


def import_file(lib, path, cameras):
    """Read `path`, match it to `cameras`, save, and return the new record."""
    points = read_points(path)
    rec = {"source": os.path.abspath(path),
           "loaded": dt.datetime.now().isoformat(timespec="seconds"),
           "points": points,
           "cameras": match(cameras, points)}
    tmp = lib.path(FILE_NAME + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(rec, f, indent=2)
    os.replace(tmp, lib.path(FILE_NAME))
    return rec


def latlon(rec, camera):
    """(lat, lon) for a camera, or (None, None)."""
    p = rec.get("cameras", {}).get(camera)
    return (p["lat"], p["lon"]) if p else (None, None)
