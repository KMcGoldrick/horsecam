"""Word (.docx) study report: maps, camera list, upload history, results per
upload and totals.

An *upload* is one batch of photos added to the library for one camera: a card
import, or the first indexing of photos already on disk.  The catalog doesn't
store an upload id, so uploads are rebuilt from the photos table: a camera's
photos whose `imported` times are less than UPLOAD_GAP apart (and share a
card label) are one upload.  The per-run CSVs in logs\\ are matched back by
photo hash to add how many files were skipped as already imported; an import
that added nothing new is listed from its log alone.
"""
import csv
import datetime as dt
import glob
import io
import os
import re

import pandas as pd
from matplotlib.figure import Figure

from . import analysis
from . import camera_history as CH

UPLOAD_GAP = pd.Timedelta(minutes=30)
_LOG_NAME = re.compile(r"^(import|index)_(\d{8}_\d{6})_(.+)\.csv$")

# ------------------------------------------------------------------ data
def _photo_table(lib, horse_conf):
    rows = lib.db.query(
        "SELECT p.id, p.sha1, p.camera, p.kind, p.taken, p.card_label, p.imported, "
        "d.status, d.horse_conf, d.n_horses, m.horse, o.people, o.animals "
        "FROM photos p LEFT JOIN detections d ON d.photo_id=p.id "
        "LEFT JOIN manual m ON m.photo_id=p.id LEFT JOIN others o ON o.photo_id=p.id")
    df = pd.DataFrame(rows, columns=["id", "sha1", "camera", "kind", "taken", "card_label",
                                     "imported", "status", "horse_conf", "n_horses",
                                     "manual", "people", "animals"])
    df["taken"] = pd.to_datetime(df["taken"], errors="coerce")
    df["imported"] = pd.to_datetime(df["imported"], errors="coerce")
    df["card_label"] = df["card_label"].fillna("")
    df["checked"] = df["status"].notna() & (df["kind"] == "image")
    model = df["horse_conf"].fillna(0) >= float(horse_conf)
    df["is_horse"] = (df["manual"].map({1: True, 0: False}).where(df["manual"].notna(), model)
                      .astype(bool) & df["checked"])
    df["n_horses"] = df["n_horses"].fillna(0).astype(int)
    df.loc[df["is_horse"] & (df["n_horses"] < 1), "n_horses"] = 1
    df["has_people"] = df["people"].fillna(0).astype(int) > 0
    df["has_animals"] = df["animals"].fillna("").map(lambda s: s not in ("", "{}"))
    df["review_open"] = (df["status"] == "review") & df["manual"].isna()
    return df


def _read_logs(lib):
    """{log file: {"kind", "stamp", "camera", "counts": {result: n}, "shas": set}}."""
    out = {}
    for path in glob.glob(lib.path("logs", "*.csv")):
        m = _LOG_NAME.match(os.path.basename(path))
        if not m:
            continue
        kind, stamp, cam = m.groups()
        counts, shas = {}, set()
        try:
            with open(path, newline="", encoding="utf-8") as f:
                for row in csv.DictReader(f):
                    res = (row.get("result") or "").split(":")[0]
                    res = "failed" if res == "FAILED" else res
                    counts[res] = counts.get(res, 0) + 1
                    if res in ("copied", "added") and row.get("sha1"):
                        shas.add(row["sha1"])
        except (OSError, csv.Error, UnicodeDecodeError):
            continue
        out[path] = dict(kind=kind, camera=cam, counts=counts, shas=shas,
                         stamp=dt.datetime.strptime(stamp, "%Y%m%d_%H%M%S"))
    return out


def uploads(lib, df=None, horse_conf=0.4, gap_min=10):
    """One dict per upload, oldest first, with its results."""
    if df is None:
        df = _photo_table(lib, horse_conf)
    logs = _read_logs(lib)
    sha_log = {}
    for path, lg in logs.items():
        for s in lg["shas"]:
            sha_log[s] = path
    used = set()
    out = []
    d = df.dropna(subset=["imported"]).sort_values(["camera", "imported"])
    for cam, g in d.groupby("camera"):
        new = (g["imported"].diff() > UPLOAD_GAP) | (g["card_label"] != g["card_label"].shift())
        for _, u in g.groupby(new.cumsum()):
            log = u["sha1"].map(sha_log).dropna()
            log = log.mode().iloc[0] if len(log) else None
            lg = logs.get(log) if log else None
            if log:
                used.add(log)
            indexed = u["card_label"].iloc[0] == "indexed" or (lg and lg["kind"] == "index")
            r = _results(u, gap_min)
            r.update(camera=cam, when=pd.Timestamp(lg["stamp"]) if lg else u["imported"].min(),
                     kind="Folder index" if indexed else "Card import",
                     first_photo=u["taken"].min(), last_photo=u["taken"].max(),
                     skipped=(lg["counts"].get("duplicate", 0) if lg else None),
                     failed=(lg["counts"].get("failed", 0) if lg else None))
            out.append(r)
    # card imports that added nothing new (every file already in the library)
    for path, lg in logs.items():
        if path in used or lg["kind"] != "import" or not lg["counts"].get("duplicate"):
            continue
        r = _results(df.iloc[0:0], gap_min)
        r.update(camera=lg["camera"], when=pd.Timestamp(lg["stamp"]),
                 kind="Card import (nothing new)", first_photo=None, last_photo=None,
                 skipped=lg["counts"].get("duplicate", 0), failed=lg["counts"].get("failed", 0))
        out.append(r)
    out.sort(key=lambda r: (r["when"], r["camera"]))
    for i, r in enumerate(out, 1):
        r["n"] = i
    return out


def _results(u, gap_min):
    img = u[u["kind"] == "image"]
    chk = img[img["checked"]]
    horse = chk[chk["is_horse"]]
    visits = analysis.make_visits(horse[["camera", "taken", "n_horses"]], gap_min)
    return dict(photos=len(u), checked=len(chk), horse_photos=len(horse),
                horse_pct=(100.0 * len(horse) / len(chk)) if len(chk) else None,
                visits=len(visits), horse_days=horse["taken"].dt.date.nunique(),
                people=int(chk["has_people"].sum()), animals=int(chk["has_animals"].sum()),
                to_review=int(img["review_open"].sum()),
                waiting=int((~img["checked"]).sum()))


# ------------------------------------------------------------------ pending work
def pending_items(lib, cameras, locs):
    """Things that would make a report incomplete, as (key, detail text, count)
    triples.  Keys: unchecked, review, conflict, unapplied (counts are photos),
    unknown, no_location (counts are cameras)."""
    from . import detector
    from . import unknown_cameras as UC
    out = []
    todo = detector.todo_count(lib) or 0
    if todo:
        out.append(("unchecked", f"{todo:,} photos haven't been checked for horses yet "
                                 "(checking runs by itself; wait for it to finish).", todo))
    rows = lib.db.query(
        "SELECT p.camera, COUNT(*) FROM photos p JOIN detections d ON d.photo_id=p.id "
        "LEFT JOIN manual m ON m.photo_id=p.id WHERE d.status='review' AND m.photo_id IS NULL "
        "GROUP BY p.camera ORDER BY p.camera")
    if rows:
        n = sum(r[1] for r in rows)
        out.append(("review", f"{n:,} uncertain photos not reviewed yet ("
                              + ", ".join(f"{c} {k}" for c, k in rows) + "). Sort each camera's "
                              "review folder into yes / no, then press Apply my review.", n))
    # sorted into review\yes, review\no or horses\_not_horse but not applied yet
    decided = {f: (m, c) for f, m, c in lib.db.query(
        "SELECT p.fname, m.horse, p.camera FROM photos p LEFT JOIN manual m ON m.photo_id=p.id")}
    waiting, both = {}, {}
    for cam in lib.cameras_in_db():
        verdicts = {}
        for folder, verdict in ((lib.cam_dir(cam, "review", "yes"), 1),
                                (lib.cam_dir(cam, "review", "no"), 0),
                                (lib.not_horse_dir(cam), 0)):
            for _, _, names in os.walk(folder):
                for n in names:
                    if n in decided:
                        verdicts.setdefault(n, set()).add(verdict)
        for n, v in verdicts.items():
            if len(v) > 1:                      # a copy in yes and another in no
                both.setdefault(cam, []).append(n)
            elif decided[n][0] not in v:
                waiting[cam] = waiting.get(cam, 0) + 1
    if both:
        out.append(("conflict", "Photos sorted as both horse and not horse (a copy in "
                                "review\\yes and another in review\\no or horses\\_not_horse); "
                                "delete the wrong copy, then press Apply my review: "
                                + "; ".join(f"{c}: " + ", ".join(sorted(ns))
                                            for c, ns in sorted(both.items())),
                    sum(len(ns) for ns in both.values())))
    if waiting:
        out.append(("unapplied", f"{sum(waiting.values()):,} photos sorted in the review "
                                 "folders but not applied yet ("
                                 + ", ".join(f"{c} {k}" for c, k in sorted(waiting.items()))
                                 + "). Press Apply my review on the Cameras tab.", sum(waiting.values())))
    unk = [c for c in lib.cameras_in_db() if UC.is_unknown(c)]
    if unk:
        out.append(("unknown", f"Unknown cameras not assigned to a location yet: "
                               f"{', '.join(unk)}. Use Find unknown locations… on the "
                               "Cameras tab.", len(unk)))
    placed = set((locs or {}).get("cameras", {}))
    missing = [c for c in cameras if c in set(lib.cameras_in_db()) and c not in placed
               and not UC.is_unknown(c)]
    if missing:
        out.append(("no_location", f"No map location for: {', '.join(missing)}. Load the "
                                   "KMZ again on the Cameras tab, or add the placemark.", len(missing)))
    return out


PHOTO_KEYS = ("unchecked", "review", "conflict", "unapplied")


def pending_summary(lib, items):
    """One short line for pending_items() (plus 'busy' / 'card' items from the app),
    e.g. '71 of 53,796 photos not fully processed · 1 unknown camera'."""
    parts = []
    photos = sum(n or 0 for k, _, n in items if k in PHOTO_KEYS)
    if photos:
        total = lib.db.scalar("SELECT COUNT(*) FROM photos WHERE kind='image'") or 0
        parts.append(f"{photos:,} of {total:,} photos not fully processed")
    for k, text, n in items:
        if k == "unknown":
            parts.append(f"{n} unknown camera" + ("s" if n != 1 else ""))
        elif k == "no_location":
            parts.append(f"{n} camera" + ("s" if n != 1 else "") + " without a map location")
        elif k in ("busy", "card"):
            parts.append(text)
    return " · ".join(parts)


# ------------------------------------------------------------------ document
def _map_png(df_checked, all_cams, unit, gap_min, locs, satellite):
    horse = df_checked[df_checked["is_horse"]]
    visits = analysis.make_visits(horse, gap_min)
    fig = Figure(figsize=(10, 6.2), dpi=150)
    analysis.draw(fig, "Camera map", analysis.events(horse, visits, unit), all_cams, unit,
                  locs=locs, satellite=satellite, by_location=True)
    buf = io.BytesIO()
    fig.savefig(buf, format="png", facecolor=analysis.SURFACE)
    buf.seek(0)
    return buf


CHART_PAGES = [
    # chart, page heading, caption, figure size (in)
    ("Hour of day (all cameras)", "Horses by hour of day",
     "Photos with horses in each hour of the day (camera clock), stacked by location.",
     (9, 6)),
    ("Hour of day (per camera)", "Hour of day at each location",
     "One hour-of-day chart per location, on the same scale, to compare when each is used.",
     (9, 7.5)),
    ("Daily timeline", "Horses per day",
     "Photos with horses on each day, stacked by location. Gaps can mean a camera was down "
     "or a card hasn't been collected yet.", (9, 6)),
    ("Camera × hour heatmap", "Location × hour of day",
     "Photos with horses by location (rows) and hour of day (columns); darker = more.",
     (9, 5)),
    ("Day of week", "Horses by day of week",
     "Photos with horses on each day of the week, stacked by location.", (9, 6)),
]


def _chart_png(chart, horse, all_cams, locs, size):
    """A Histograms chart with cameras grouped by location ('Well 3E')."""
    loc_of = {c: location_of(c, locs) for c in set(all_cams) | set(horse["camera"])}
    order = list(dict.fromkeys(loc_of[c] for c in all_cams))   # keeps the map's colours
    order += sorted(set(loc_of.values()) - set(order))
    ev = pd.DataFrame({"camera": horse["camera"].map(loc_of), "t": horse["taken"]})
    fig = Figure(figsize=size, dpi=150)
    analysis.draw(fig, chart, ev, order, "photos")
    if fig._suptitle is not None:                  # the page heading says it
        fig._suptitle.set_text("")
    if chart != "Hour of day (per camera)" and fig.axes:
        fig.axes[0].set_title("", loc="left")
    fig.tight_layout()
    buf = io.BytesIO()
    fig.savefig(buf, format="png", facecolor=analysis.SURFACE)
    buf.seek(0)
    return buf


def location_of(cam, locs):
    """'Well 3E' for any camera at that placemark (a camera and its replacement share
    it); the designator when there's no placemark; the camera name if neither."""
    p = (locs or {}).get("cameras", {}).get(cam)
    if p:
        return p["name"]
    parts = CH.parse(cam)
    return parts[0] if parts else cam


def location_rows(lib, df, ups, locs, history):
    """One dict per location: uploads, first/last photo, photos, horse photos, %,
    and the dates its camera was replaced."""
    rows = {}
    for cam, g in df.groupby("camera"):
        loc = location_of(cam, locs)
        r = rows.setdefault(loc, dict(location=loc, uploads=0, first=None, last=None,
                                      photos=0, checked=0, horse=0, replaced=[]))
        img = g[g["kind"] == "image"]
        r["photos"] += len(img)
        r["checked"] += int(img["checked"].sum())
        r["horse"] += int(img["is_horse"].sum())
        for key, fn in (("first", min), ("last", max)):
            t = img["taken"].dropna()
            if len(t):
                v = t.min() if key == "first" else t.max()
                r[key] = v if r[key] is None else fn(r[key], v)
    for u in ups:
        if u["photos"]:
            loc = location_of(u["camera"], locs)
            if loc in rows:
                rows[loc]["uploads"] += 1
    for old, rec in history.get("replaced", {}).items():
        loc = location_of(old, locs)
        if loc in rows:
            rows[loc]["replaced"].append(rec["on"])
    for r in rows.values():
        r["pct"] = (100.0 * r["horse"] / r["checked"]) if r["checked"] else None
    return sorted(rows.values(), key=lambda r: r["location"])


def build(lib, out_path, *, cameras, locs, history, horse_conf, gap_min, title,
          start=None, end=None, unit="visits", satellite=True, progress=None, pending=None):
    """Write the report: map and one table by location, then one chart per page.  start/end (YYYY-MM-DD)
    limit which uploads are included, by upload date.  `pending` is a one-line
    note of unfinished work ('' = none).  Returns a summary dict."""
    from docx import Document
    from docx.enum.table import WD_TABLE_ALIGNMENT
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Inches, Pt, RGBColor

    step = progress or (lambda done, total, msg="": None)
    step(0, 3, "Report: reading the catalog…")
    df = _photo_table(lib, horse_conf)
    ups = uploads(lib, df, horse_conf, gap_min)
    sel = df.dropna(subset=["imported"])
    if start:
        ups = [u for u in ups if u["when"] >= pd.Timestamp(start)]
        sel = sel[sel["imported"] >= pd.Timestamp(start)]
    if end:
        stop = pd.Timestamp(end) + pd.Timedelta(days=1)
        ups = [u for u in ups if u["when"] < stop]
        sel = sel[sel["imported"] < stop]
    rows = location_rows(lib, sel, ups, locs, history)
    all_cams = list(cameras) + sorted(set(lib.cameras_in_db()) - set(cameras))

    doc = Document()
    sec = doc.sections[0]
    for side in ("left_margin", "right_margin", "top_margin", "bottom_margin"):
        setattr(sec, side, Inches(0.8))
    doc.styles["Normal"].font.name = "Calibri"
    doc.styles["Normal"].font.size = Pt(10.5)

    def small_note(text, color=(0x52, 0x51, 0x4E)):
        p = doc.add_paragraph()
        r = p.add_run(text)
        r.font.size = Pt(9)
        r.font.italic = True
        r.font.color.rgb = RGBColor(*color)
        return p

    doc.add_heading(title or "Trail-camera horse report", 0)
    scope = ("all uploads" if not (start or end) else
             f"uploads {start or 'from the start'} to {end or 'now'}")
    doc.add_paragraph(f"{dt.datetime.now():%B %d, %Y} · {scope}")
    if pending:
        small_note(f"Not fully up to date: {pending}. Numbers may change slightly once these "
                   "are finished.", (0xB0, 0x3A, 0x00))

    step(1, 3, "Report: drawing the map…")
    if (locs or {}).get("cameras"):
        chk = sel[sel["checked"] & (sel["kind"] == "image")]
        doc.add_picture(_map_png(chk, all_cams, "photos", gap_min, locs, satellite),
                        width=Inches(6.9))
        doc.paragraphs[-1].alignment = WD_ALIGN_PARAGRAPH.CENTER
        small_note("Dot size and number: photos with horses at each location, as in the "
                   "table below.")

    step(2, 3, "Report: table…")
    marks = "¹²³⁴⁵⁶⁷⁸⁹"
    foot = []
    headers = ["Location", "Uploads", "First date", "Last date", "Photos", "% with horses",
               "Photos with horses"]
    t = doc.add_table(rows=1, cols=len(headers))
    t.style = "Light Grid Accent 1"
    t.alignment = WD_TABLE_ALIGNMENT.CENTER
    for i, h in enumerate(headers):
        t.rows[0].cells[i].text = h
    tr = t.rows[0]._tr.get_or_add_trPr()
    el = OxmlElement("w:tblHeader")
    el.set(qn("w:val"), "true")
    tr.append(el)

    def d(x):
        return "–" if x is None else x.strftime("%Y-%m-%d")

    def pct(x):
        return "–" if x is None else f"{x:.1f}%"

    for r in rows:
        name = r["location"]
        for on in sorted(r["replaced"]):
            if len(foot) < len(marks):
                foot.append(f"{marks[len(foot)]} Camera replaced {on}.")
                name += marks[len(foot) - 1]
        vals = [name, f"{r['uploads']:,}", d(r["first"]), d(r["last"]), f"{r['photos']:,}",
                pct(r["pct"]), f"{r['horse']:,}"]
        for i, v in enumerate(vals):
            t.add_row() if i == 0 else None
            t.rows[-1].cells[i].text = v
    tot_checked = sum(r["checked"] for r in rows)
    tot_horse = sum(r["horse"] for r in rows)
    firsts = [r["first"] for r in rows if r["first"] is not None]
    lasts = [r["last"] for r in rows if r["last"] is not None]
    total = ["Total", f"{sum(r['uploads'] for r in rows):,}",
             d(min(firsts)) if firsts else "–", d(max(lasts)) if lasts else "–",
             f"{sum(r['photos'] for r in rows):,}",
             pct(100.0 * tot_horse / tot_checked if tot_checked else None), f"{tot_horse:,}"]
    t.add_row()
    for i, v in enumerate(total):
        t.rows[-1].cells[i].text = v
    for ri, row in enumerate(t.rows):
        for ci, c in enumerate(row.cells):
            for p in c.paragraphs:
                if ci > 0 and ri > 0:
                    p.alignment = WD_ALIGN_PARAGRAPH.RIGHT
                for run in p.runs:
                    run.font.size = Pt(10)
                    if ri == 0 or ri == len(t.rows) - 1:
                        run.font.bold = True
    for text in foot:
        small_note(text)
    small_note("First and last date: the first and last photo from each location. "
               "% with horses is out of the photos checked; your review decisions count.")

    from docx.enum.text import WD_BREAK
    horse = sel[sel["checked"] & (sel["kind"] == "image") & sel["is_horse"]]
    for i, (chart, heading, caption, size) in enumerate(CHART_PAGES):
        step(3, 3 + len(CHART_PAGES), f"Report: {heading.lower()}…")
        doc.add_paragraph().add_run().add_break(WD_BREAK.PAGE)
        doc.add_heading(heading, 1)
        if horse.empty:
            doc.add_paragraph("No photos with horses in these uploads.")
            continue
        doc.add_picture(_chart_png(chart, horse, all_cams, locs, size), width=Inches(6.9))
        doc.paragraphs[-1].alignment = WD_ALIGN_PARAGRAPH.CENTER
        small_note(caption)

    step(3 + len(CHART_PAGES), 3 + len(CHART_PAGES), "Report: saving…")
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    doc.save(out_path)
    return dict(path=out_path, uploads=sum(r["uploads"] for r in rows), locations=len(rows),
                photos=sum(r["photos"] for r in rows), horse_photos=tot_horse,
                horse_pct=(100.0 * tot_horse / tot_checked) if tot_checked else None)
