"""Work out which camera a card came from by what its photos look at.

Trail-cam photos carry no serial number or GPS, but every camera watches a
fixed scene.  Each photo is shrunk to a 64×36 thumbnail (info bar cropped
off) and described two ways: its brightness pattern and its edges (edges hold
up better as the light changes).  A card photo's similarity to a camera is
the mean of its three closest reference photos from that camera, comparing
day with day and night (infrared, colourless) with night.  The card's score
is the average over ~30 card photos, divided by how well that camera's own
photos match each other (its baseline), so busy and plain scenes compare
fairly.

Tested on this study's photos (references from the first half of each
camera's photos, cards from the second half): every card of 20+ photos was
placed correctly.  Cards from a camera with no references scored at most
0.66 of a baseline, so below LEVEL_STRONG the result is only a suggestion.
"""
import os

import numpy as np
from PIL import Image

from . import camera_history as CH

W, H = 64, 36
BAR = 0.06              # bottom share of the frame holding the date/temperature bar
REF_PER_CAMERA = 40
CARD_SAMPLE = 30
TOP_K = 3
LEVEL_STRONG = 0.65     # score / baseline at or above this: confident match
LEVEL_POSSIBLE = 0.45   # below this: doesn't look like any known camera
MIN_LEAD = 0.15         # strong also needs this lead over the next camera
SETUP_HOURS = 3         # a camera's first photos are set-up test shots, not its view


def _unit(v):
    v = v.ravel().astype(np.float32)
    v -= v.mean()
    n = np.linalg.norm(v)
    return v / n if n else v


def features(path):
    """(is_night, brightness vector, edge vector) or None if unreadable."""
    try:
        with Image.open(path) as im:
            im.draft("RGB", (320, 180))                  # fast reduced JPEG decode
            im = im.convert("RGB")
            w, h = im.size
            im = im.crop((0, 0, w, int(h * (1 - BAR)))).resize((W, H), Image.BILINEAR)
    except Exception:
        return None
    a = np.asarray(im, dtype=np.float32)
    night = (np.abs(a[..., 0] - a[..., 1]).mean() + np.abs(a[..., 1] - a[..., 2]).mean()) < 6
    g = a.mean(axis=2)
    edges = np.abs(np.diff(g, axis=1))[:-1] + np.abs(np.diff(g, axis=0))[:, :-1]
    return bool(night), _unit(g), _unit(edges)


def _spread(items, n):
    """n items evenly spaced through a list."""
    if len(items) <= n:
        return list(items)
    step = len(items) / n
    return [items[int(i * step)] for i in range(n)]


class Refs:
    """Reference photos for one camera."""

    def __init__(self, feats, paths):
        self.night = np.array([f[0] for f in feats])
        self.g = np.stack([f[1] for f in feats])
        self.e = np.stack([f[2] for f in feats])
        self.paths = paths
        self.baseline = self._baseline()

    def _sims(self, f, skip=None):
        """Similarity to every reference, with -inf for ones in the other light."""
        sims = self.g @ f[1] + self.e @ f[2]
        keep = self.night == f[0]
        if skip is not None:
            keep[skip] = False
        if not keep.any():                                   # no photos in that light
            keep = np.ones(len(sims), bool)
            if skip is not None:
                keep[skip] = False
        return np.where(keep, sims, -np.inf)

    def similarity(self, f, skip=None):
        s = np.sort(self._sims(f, skip))[::-1]
        s = s[np.isfinite(s)]
        return float(s[:TOP_K].mean()) if len(s) else 0.0

    def closest(self, f):
        """Path of the reference photo that looks most like `f`."""
        return self.paths[int(np.argmax(self._sims(f)))]

    def _baseline(self):
        if len(self.night) < 2:
            return 1.0
        f = list(zip(self.night, self.g, self.e))
        return max(0.05, float(np.median([self.similarity(f[i], skip=i) for i in range(len(f))])))


def build_refs(lib, cameras, history=None, before=None):
    """{camera: Refs} from photos already in the catalog.  Half the references
    come from the camera's most recent photos (closest to what a new card will
    show), half from its whole history.  A replacement camera with no photos of
    its own yet has no references; suggest() moves a match on the camera it
    replaced over to it by date.  `before` (ISO date) limits to older photos."""
    out = {}
    for cam in cameras:
        # skip the first hours: test shots while setting the camera up (indoors, hands)
        sql = ("SELECT rel_path FROM photos WHERE camera=? AND kind='image' AND taken >= "
               "(SELECT datetime(MIN(taken), ?) FROM photos WHERE camera=? AND kind='image')")
        args = [cam, f"+{SETUP_HOURS} hours", cam]
        if before:
            sql += " AND taken < ?"
            args.append(before)
        paths = [r[0] for r in lib.db.query(sql + " ORDER BY taken", args)]
        if not paths:
            continue
        recent = paths[-max(len(paths) // 5, 1):]
        pick = list(dict.fromkeys(_spread(recent, REF_PER_CAMERA // 2) +
                                  _spread(paths, REF_PER_CAMERA // 2)))
        got = [(f, lib.abs(p)) for f, p in ((features(lib.abs(p)), p) for p in pick) if f]
        if got:
            out[cam] = Refs([f for f, _ in got], [p for _, p in got])
    return out


def _site(cam):
    p = CH.parse(cam)
    return p[0] if p else cam


def card_sample(files, n=CARD_SAMPLE):
    from .importer import IMAGE_EXT
    imgs = [f for f in files if os.path.splitext(f)[1].lower() in IMAGE_EXT]
    return _spread(imgs, n)


def match(paths, refs, show=3, candidates=3):
    """Rank cameras for a set of card photos.  Returns
    {"ranking": [(camera, ratio), ...] best first, "level": strong|possible|none,
     "photos": photos compared,
     "examples": {"card": [card photo, ...],
                  "cameras": {camera: [its closest photo to each card photo, ...]}}}
    The examples (daytime first, spread through the card) are for a person to
    compare by eye."""
    got = [(f, p) for f, p in ((features(p), p) for p in paths) if f]
    feats = [f for f, _ in got]
    if not feats or not refs:
        return {"ranking": [], "level": "none", "photos": len(feats),
                "examples": {"card": [], "cameras": {}}}
    ranking = []
    for cam, r in refs.items():
        score = np.mean([r.similarity(f) for f in feats])
        ranking.append((cam, float(score / r.baseline)))
    ranking.sort(key=lambda x: -x[1])
    best = ranking[0][1]
    # a camera and its replacement watch the same scene, so the lead that counts
    # is over the best camera at another site
    other = [s for c, s in ranking if _site(c) != _site(ranking[0][0])]
    lead = best - (other[0] if other else 0)
    level = ("strong" if best >= LEVEL_STRONG and lead >= MIN_LEAD else
             "possible" if best >= LEVEL_POSSIBLE else "none")
    # daylight photos are far easier to recognise by eye than infrared ones
    day = [g for g in got if not g[0][0]]
    shown = _spread(day, show) if len(day) >= show else (
        day + _spread([g for g in got if g[0][0]], show - len(day)))
    examples = {"card": [p for _, p in shown],
                "cameras": {cam: [refs[cam].closest(f) for f, _ in shown]
                            for cam, _ in ranking[:candidates]}}
    return {"ranking": ranking, "level": level, "photos": len(feats), "examples": examples}


def follow(cam, history, card_last=None):
    """`cam`, or the camera that replaced it if the card's photos run past the
    swap date (the scene is the same; the camera isn't)."""
    while CH.is_replaced(history, cam):
        r = history["replaced"][cam]
        if card_last is None or card_last.date().isoformat() > r["on"]:
            cam = r["by"]
        else:
            break
    return cam


def suggest(result, history, card_last=None):
    """The camera to pre-select, or None when nothing matches."""
    if not result["ranking"] or result["level"] == "none":
        return None
    return follow(result["ranking"][0][0], history, card_last)
