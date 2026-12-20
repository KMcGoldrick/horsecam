"""Work out which location each unknown camera (Unknown-1, …) was at.

Three kinds of evidence, combined into a best overall fit:

1. Elimination: a card swap keeps the camera, so at one location only one
   camera's photos can cover a given time.  A location whose camera (or its
   replacement) has photos during the unknown's dates is ruled out, and so is
   one whose old card was still taking photos after the unknown's first photo.
   Two unknowns whose dates overlap can't be at the same location.
2. Timing: the new card's first photo (often a hand on the lens while setting
   up) comes minutes after the old card's last photo at the same location.
3. Scene: how much the unknown's photos look like each location's own photos
   (scene.py).  Weak for cameras that were knocked, re-aimed or overgrown.

Nothing is moved: the person checks by eye and then uses 'Unknown camera is…'.
"""
import itertools

import pandas as pd

from . import camera_history as CH
from . import scene
from . import unknown_cameras as UC

CLOCK_SLACK = pd.Timedelta(minutes=2)    # camera clocks are read to the second
SAMPLE = 60                              # unknown photos compared by scene
UNVISITED = None                         # "no unknown here" in an assignment


def _site(cam):
    p = CH.parse(cam)
    return p[0] if p else None


def _spans(lib):
    """{camera: (first photo, last photo, count)}."""
    return {c: (pd.Timestamp(a), pd.Timestamp(b), n) for c, a, b, n in lib.db.query(
        "SELECT camera, MIN(taken), MAX(taken), COUNT(*) FROM photos "
        "WHERE taken IS NOT NULL GROUP BY camera")}


def _times(lib, cam):
    return pd.to_datetime(pd.Series([r[0] for r in lib.db.query(
        "SELECT taken FROM photos WHERE camera=? AND taken IS NOT NULL ORDER BY taken",
        (cam,))]))


def timing_bonus(gap):
    """Score for how soon after the old card's last photo the unknown started."""
    if gap is None:
        return 0.0
    if gap <= pd.Timedelta(minutes=15):
        return 0.6
    if gap <= pd.Timedelta(hours=2):
        return 0.3
    if gap <= pd.Timedelta(hours=12):
        return 0.1
    return 0.0


def gap_text(gap):
    if gap is None:
        return "–"
    m = int(gap.total_seconds() // 60)
    if m < 60:
        return f"{m} min"
    if m < 48 * 60:
        return f"{m // 60} h {m % 60:02d} min"
    return f"{m // (24 * 60)} days"


def _sample_photos(lib, cam, n):
    """Photo paths spread through the camera's photos, skipping set-up shots."""
    rows = lib.db.query(
        "SELECT rel_path FROM photos WHERE camera=? AND kind='image' AND taken >= "
        "(SELECT datetime(MIN(taken), ?) FROM photos WHERE camera=? AND kind='image') "
        "ORDER BY taken", (cam, f"+{scene.SETUP_HOURS} hours", cam))
    paths = [lib.abs(r[0]) for r in rows]
    if not paths:                      # all photos within the first hours
        paths = [lib.abs(r[0]) for r in lib.db.query(
            "SELECT rel_path FROM photos WHERE camera=? AND kind='image' ORDER BY taken",
            (cam,))]
    return scene._spread(paths, n)


def first_photo(lib, cam):
    r = lib.db.query("SELECT rel_path, taken FROM photos WHERE camera=? AND kind='image' "
                     "ORDER BY taken LIMIT 1", (cam,))
    return (lib.abs(r[0][0]), pd.Timestamp(r[0][1])) if r else (None, None)


def midday_photo(lib, cam, after=None):
    """A daytime photo (11:00–14:59), a third of the way through the camera's photos."""
    sql = ("SELECT rel_path, taken FROM photos WHERE camera=? AND kind='image' "
           "AND CAST(substr(taken, 12, 2) AS INTEGER) BETWEEN 11 AND 14")
    args = [cam]
    if after is not None:
        sql += " AND taken >= ?"
        args.append(str(after))
    rows = lib.db.query(sql + " ORDER BY taken", args)
    if not rows:
        return None, None
    p, t = rows[len(rows) // 3]
    return lib.abs(p), pd.Timestamp(t)


def last_photo_before(lib, cams, t):
    """(path, time, camera) of the newest photo from any of `cams` before time t."""
    best = None
    for c in cams:
        r = lib.db.query("SELECT rel_path, taken FROM photos WHERE camera=? AND taken < ? "
                         "ORDER BY taken DESC LIMIT 1", (c, str(t)))
        if r and (best is None or r[0][1] > best[1]):
            best = (lib.abs(r[0][0]), r[0][1], c)
    return (best[0], pd.Timestamp(best[1]), best[2]) if best else (None, None, None)


def analyse(lib, cameras, history, locs=None, progress=None):
    """Evidence for every unknown camera.  Returns
    {"unknowns": [{camera, photos, first, last, first_path, midday_path,
                   candidates: [{site, camera, place, old_last, old_last_path, gap,
                                 scene, score, closest_path, notes}],
                   ruled_out: [(site, reason)]}],
     "best": [(unknown, site or None)],
     "unvisited": [site, ...]  locations with no new card that no unknown is placed at}"""
    step = progress or (lambda done, total, msg="": None)
    spans = _spans(lib)
    unknowns = [c for c in spans if UC.is_unknown(c)]
    known = [c for c in spans if not UC.is_unknown(c)]
    sites = {}
    for c in known:
        s = _site(c)
        if s:
            sites.setdefault(s, []).append(c)
    loc_names = {}
    for c, p in ((locs or {}).get("cameras") or {}).items():
        if _site(c):
            loc_names[_site(c)] = p.get("name", "")

    step(0, len(unknowns) + 1, "Reading each location's photos…")
    refs = scene.build_refs(lib, known, history)
    out = []
    for i, unk in enumerate(sorted(unknowns, key=lambda c: spans[c][0]), 1):
        step(i, len(unknowns) + 1, f"Comparing {unk}…")
        s, e, n = spans[unk]
        fp, _ = first_photo(lib, unk)
        mp, mt = midday_photo(lib, unk)
        feats = [f for f in (scene.features(p) for p in _sample_photos(lib, unk, SAMPLE)) if f]
        mid_f = scene.features(mp) if mp else None
        cands, ruled = [], []
        for site, cams in sorted(sites.items()):
            # another camera at this site taking photos while the unknown was out
            busy = []
            for c in cams:
                t = _times(lib, c)
                inside = t[(t > s + CLOCK_SLACK) & (t < e - CLOCK_SLACK)]
                if len(inside):
                    busy.append((c, inside.iloc[0], inside.iloc[-1], len(inside)))
            if busy:
                c, a, b, k = busy[0]
                when = (f"on {a:%Y-%m-%d} ({a:%H:%M}–{b:%H:%M})" if a.date() == b.date()
                        else f"between {a:%Y-%m-%d} and {b:%Y-%m-%d}")
                ruled.append((site, f"{c} has {k:,} photos of its own {when}, while {unk} "
                                    "was taking photos"))
                continue
            old_path, old_t, old_cam = last_photo_before(lib, cams, s + CLOCK_SLACK)
            gap = (s - old_t) if old_t is not None else None
            in_field = scene.follow(old_cam or cams[0], history, s)
            sc = None
            closest = None
            ref_cams = [c for c in cams if c in refs]
            if feats and ref_cams:
                ratios = []
                for c in ref_cams:
                    r = refs[c]
                    ratios.append(sum(r.similarity(f) for f in feats) / len(feats) / r.baseline)
                sc = max(ratios)
                best_ref = refs[ref_cams[ratios.index(sc)]]
                if mid_f:
                    closest = best_ref.closest(mid_f)
            notes = []
            if gap is not None and gap <= pd.Timedelta(minutes=15):
                notes.append(f"{unk} started {gap_text(gap)} after this location's old card "
                             "stopped: looks like the card swap")
            elif gap is not None and gap <= pd.Timedelta(hours=12):
                notes.append(f"{unk} started {gap_text(gap)} after the old card stopped, "
                             "the same day")
            elif gap is not None:
                notes.append(f"old card had already stopped {gap_text(gap)} before")
            if sc is not None and sc >= scene.LEVEL_STRONG:
                notes.append("photos look like this location")
            elif sc is not None and sc < scene.LEVEL_POSSIBLE:
                notes.append("photos don't look much like this location (camera moved, "
                             "re-aimed or overgrown?)")
            cands.append(dict(site=site, camera=in_field, place=loc_names.get(site, ""),
                              old_last=old_t, old_last_path=old_path, gap=gap, scene=sc,
                              score=(sc or 0.0) + timing_bonus(gap),
                              closest_path=closest, notes=notes))
        cands.sort(key=lambda c: -c["score"])
        out.append(dict(camera=unk, photos=n, first=s, last=e, first_path=fp,
                        midday_path=mp, midday=mt, candidates=cands, ruled_out=ruled))

    # locations with no photos at all since the unknowns started: no new card imported
    start = min((u["first"] for u in out), default=None)
    waiting = [site for site, cams in sorted(sites.items())
               if start is not None and all(spans[c][1] < start for c in cams)]
    best, unvisited = best_fit(out, spans, waiting)
    step(len(unknowns) + 1, len(unknowns) + 1, "")
    return dict(unknowns=out, best=best, unvisited=unvisited)


def best_fit(unknowns, spans, all_sites):
    """Assignment of unknowns to locations with the highest total score.  Two
    unknowns can share a location only if their dates don't overlap."""
    if not unknowns:
        return [], []
    options = [[c["site"] for c in u["candidates"]] + [UNVISITED] for u in unknowns]
    score = {(u["camera"], c["site"]): c["score"] for u in unknowns for c in u["candidates"]}
    best, best_score = None, -1.0
    if _count(options) > 200000:            # far more unknowns than expected: greedy
        pick = [o[0] for o in options]
        best = list(zip([u["camera"] for u in unknowns], pick))
    else:
        for pick in itertools.product(*options):
            ok = True
            for (i, a), (j, b) in itertools.combinations(enumerate(pick), 2):
                if a is not None and a == b:
                    ua, ub = unknowns[i], unknowns[j]
                    if ua["first"] <= ub["last"] and ub["first"] <= ua["last"]:
                        ok = False
                        break
            if not ok:
                continue
            total = sum(score[(u["camera"], s)] for u, s in zip(unknowns, pick) if s)
            # prefer placing an unknown somewhere over leaving it out
            total += 0.01 * sum(1 for s in pick if s)
            if total > best_score:
                best, best_score = list(zip([u["camera"] for u in unknowns], pick)), total
    used = {s for _, s in best if s}
    return best, [s for s in all_sites if s not in used]


def _count(options):
    n = 1
    for o in options:
        n *= len(o)
    return n
