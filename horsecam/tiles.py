"""Satellite basemap: Esri World Imagery tiles, cached on disk for offline use.

Google's satellite tiles can't be downloaded without a paid Maps API key, so
the map uses Esri World Imagery (free, attribution required).  Tiles are kept
in %APPDATA%\\HorseCam\\tiles so the map still works on the island without
signal once an area has been viewed once.

Coordinates are Web Mercator metres (EPSG:3857), the tiles' own projection.
"""
import io
import math
import os
import urllib.request
from concurrent.futures import ThreadPoolExecutor

from .settings import APP_DIR

URL = ("https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/"
       "MapServer/tile/{z}/{y}/{x}")
ATTRIBUTION = "Imagery: Esri, Maxar, Earthstar Geographics, and the GIS User Community"
CACHE_DIR = os.path.join(APP_DIR, "tiles", "esri_world_imagery")
R = 6378137.0                         # Web Mercator sphere radius (m)
WORLD = 2 * math.pi * R               # width of the world in metres
TILE = 256
MAX_ZOOM = 18
MAX_TILES = 100                       # per image; keeps a careless request small


def to_merc(lat, lon):
    x = math.radians(lon) * R
    y = math.log(math.tan(math.pi / 4 + math.radians(lat) / 2)) * R
    return x, y


def _tile_xy(x, y, z):
    n = 2 ** z
    return (int((x + WORLD / 2) / WORLD * n), int((WORLD / 2 - y) / WORLD * n))


def _fetch(z, tx, ty, timeout):
    path = os.path.join(CACHE_DIR, str(z), str(tx), f"{ty}.jpg")
    if os.path.isfile(path):
        with open(path, "rb") as f:
            return f.read()
    req = urllib.request.Request(URL.format(z=z, x=tx, y=ty),
                                 headers={"User-Agent": "HorseCam/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data = r.read()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "wb") as f:
        f.write(data)
    os.replace(tmp, path)
    return data


def image(x0, x1, y0, y1, width_px=1200, timeout=10):
    """Stitched satellite image covering the Web Mercator box, as
    (PIL.Image, (left, right, bottom, top)) ready for imshow(extent=...).
    Raises OSError when tiles can't be downloaded (offline and not cached)."""
    from PIL import Image
    z = int(math.log2(width_px * WORLD / (TILE * max(x1 - x0, 1.0))))
    z = max(0, min(MAX_ZOOM, z))
    while True:
        ax0, ay0 = _tile_xy(x0, y1, z)            # top-left tile
        ax1, ay1 = _tile_xy(x1, y0, z)            # bottom-right tile
        if (ax1 - ax0 + 1) * (ay1 - ay0 + 1) <= MAX_TILES or z == 0:
            break
        z -= 1
    coords = [(tx, ty) for ty in range(ay0, ay1 + 1) for tx in range(ax0, ax1 + 1)]
    with ThreadPoolExecutor(max_workers=8) as pool:
        blobs = list(pool.map(lambda c: _fetch(z, c[0], c[1], timeout), coords))
    out = Image.new("RGB", ((ax1 - ax0 + 1) * TILE, (ay1 - ay0 + 1) * TILE))
    for (tx, ty), data in zip(coords, blobs):
        out.paste(Image.open(io.BytesIO(data)).convert("RGB"),
                  ((tx - ax0) * TILE, (ty - ay0) * TILE))
    size = WORLD / 2 ** z
    left, top = ax0 * size - WORLD / 2, WORLD / 2 - ay0 * size
    return out, (left, left + (ax1 - ax0 + 1) * size, top - (ay1 - ay0 + 1) * size, top)
