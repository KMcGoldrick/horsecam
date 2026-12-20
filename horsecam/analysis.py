"""Turn detections into horse-attendance tables and histograms.

Counting unit
-------------
Trail cams fire bursts, so one horse standing in front of a camera for 20
minutes can produce 100+ photos.  "Visits" groups a camera's horse photos into
one event whenever consecutive photos are less than `gap_min` minutes apart;
the visit is timed by its first photo.  "Photos" counts every horse photo.
Visits is usually the better attendance measure; photos is closer to
"time spent in view".
"""
import math
import os

import pandas as pd
from matplotlib.figure import Figure

from . import tiles
from . import camera_history
from .camera_history import parse as parse_camera

# Fixed categorical order (camera keeps its color in every chart).
SERIES = ["#2a78d6", "#eb6834", "#1baf7a", "#eda100", "#e87ba4",
          "#008300", "#6250d6", "#e34948"]
INK, INK2, GRID, SURFACE = "#0b0b0b", "#52514e", "#e6e5e1", "#fcfcfb"

CHARTS = [
    "Hour of day (all cameras)",
    "Hour of day (per camera)",
    "Daily timeline",
    "Camera × hour heatmap",
    "Day of week",
    "Camera map",
]
NO_LOCATIONS = "No camera locations yet: load a KMZ on the Cameras tab."


def load_photos(lib, horse_conf):
    """One row per analysed image with an is_horse flag (manual review wins)."""
    rows = lib.db.query(
        "SELECT p.id, p.camera, p.taken, p.fname, p.rel_path, d.horse_conf, d.n_horses, "
        "d.status, m.horse FROM photos p "
        "JOIN detections d ON d.photo_id=p.id "
        "LEFT JOIN manual m ON m.photo_id=p.id WHERE p.kind='image'")
    df = pd.DataFrame(rows, columns=["id", "camera", "taken", "fname", "rel_path",
                                     "horse_conf", "n_horses", "status", "manual"])
    df["taken"] = pd.to_datetime(df["taken"])
    model_says = df["horse_conf"].fillna(0) >= float(horse_conf)
    df["is_horse"] = df["manual"].map({1: True, 0: False}).where(
        df["manual"].notna(), model_says).astype(bool)
    df["n_horses"] = df["n_horses"].fillna(0).astype(int)
    df.loc[df["is_horse"] & (df["n_horses"] < 1), "n_horses"] = 1
    return df


def filter_df(df, start=None, end=None, cameras=None):
    if start:
        df = df[df["taken"] >= pd.Timestamp(start)]
    if end:
        df = df[df["taken"] < pd.Timestamp(end) + pd.Timedelta(days=1)]
    if cameras:
        df = df[df["camera"].isin(cameras)]
    return df


def make_visits(horse_df, gap_min):
    cols = ["camera", "visit", "start", "end", "minutes", "photos", "max_horses"]
    if horse_df.empty:
        return pd.DataFrame(columns=cols)
    out = []
    gap = pd.Timedelta(minutes=float(gap_min))
    for cam, g in horse_df.sort_values("taken").groupby("camera"):
        vid = (g["taken"].diff() > gap).cumsum()
        for v, gv in g.groupby(vid):
            s, e = gv["taken"].min(), gv["taken"].max()
            out.append([cam, int(v) + 1, s, e, round((e - s).total_seconds() / 60, 1),
                        len(gv), int(gv["n_horses"].max())])
    return pd.DataFrame(out, columns=cols)


def events(horse_df, visits, unit):
    """(camera, time) table for whatever we are counting."""
    if unit == "visits":
        return visits.rename(columns={"start": "t"})[["camera", "t"]]
    return horse_df.rename(columns={"taken": "t"})[["camera", "t"]]


def _style(ax, title, ylabel):
    ax.set_facecolor(SURFACE)
    ax.set_title(title, loc="left", color=INK, fontsize=11, fontweight="bold")
    ax.set_ylabel(ylabel, color=INK2)
    ax.tick_params(colors=INK2, labelsize=8.5)
    for s in ("top", "right"):
        ax.spines[s].set_visible(False)
    for s in ("left", "bottom"):
        ax.spines[s].set_color(GRID)
    ax.grid(axis="y", color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)


def _cam_colors(all_cams):
    """Fixed color per camera.  A replacement camera (same designator as an earlier
    one) takes the next free color after every site has one, so adding it never
    repaints the other cameras."""
    seen, first, extra = set(), [], []
    for c in all_cams:
        p = parse_camera(c)
        site = p[0] if p else c
        (extra if site in seen else first).append(c)
        seen.add(site)
    return {c: SERIES[i % len(SERIES)] for i, c in enumerate(first + extra)}


def _stacked(ax, table, colors, x, width=0.85):
    bottom = None
    for cam in table.columns:
        vals = table[cam].values
        ax.bar(x, vals, width, bottom=bottom, color=colors[cam], label=cam,
               edgecolor=SURFACE, linewidth=1)
        bottom = vals if bottom is None else bottom + vals


class _Proj:
    """Web Mercator (the satellite tiles' projection) shifted to (lat0, lon0) and
    scaled to true kilometres there, so the scale bar is right over an island."""

    def __init__(self, lat0, lon0):
        self.mx0, self.my0 = tiles.to_merc(lat0, lon0)
        self.k = math.cos(math.radians(lat0)) / 1000

    def km(self, lat, lon):
        mx, my = tiles.to_merc(lat, lon)
        return (mx - self.mx0) * self.k, (my - self.my0) * self.k

    def merc(self, x, y):
        return self.mx0 + x / self.k, self.my0 + y / self.k

    def from_merc(self, mx, my):
        return (mx - self.mx0) * self.k, (my - self.my0) * self.k


def _clusters(xy, within_km):
    """Group keys whose points are within `within_km` of each other (single linkage)."""
    groups = []
    for k, (x, y) in xy.items():
        near = [g for g in groups if any(math.hypot(x - xy[o][0], y - xy[o][1]) <= within_km
                                         for o in g)]
        merged = [k] + [o for g in near for o in g]
        groups = [g for g in groups if g not in near] + [merged]
    return groups


def _scale_bar(ax, x0, x1, y0, y1, on_photo=False):
    from matplotlib import patheffects as pe
    ink, halo = ("white", INK) if on_photo else (INK2, SURFACE)
    fx = [pe.withStroke(linewidth=3, foreground=halo)]
    span = (x1 - x0) * 0.25
    step = next(s for s in (0.05, 0.1, 0.2, 0.25, 0.5, 1, 2, 5, 10, 20, 50) if s >= span / 2)
    bx, by = x0 + (x1 - x0) * 0.04, y0 + (y1 - y0) * 0.05
    ax.plot([bx, bx + step], [by, by], color=ink, linewidth=2, solid_capstyle="butt",
            path_effects=fx, zorder=5)
    ax.text(bx + step / 2, by + (y1 - y0) * 0.02,
            f"{step:g} km" if step >= 1 else f"{step * 1000:g} m",
            ha="center", va="bottom", fontsize=8, color=ink, path_effects=fx, zorder=5)


def _draw_map(fig, ev, all_cams, unit, subtitle, locs, satellite=False, by_location=False):
    ylabel = "Horse visits" if unit == "visits" else "Horse photos"
    placed = {c: locs["cameras"][c] for c in all_cams if c in (locs or {}).get("cameras", {})}
    if not placed:
        ax = fig.add_subplot(111)
        ax.axis("off")
        ax.text(0.5, 0.5, NO_LOCATIONS, ha="center", va="center", color=INK2, fontsize=12)
        return
    cam_colors = _cam_colors(all_cams)
    cam_counts = ev["camera"].value_counts() if not ev.empty else pd.Series(dtype=int)
    # cameras at the same placemark (a camera and its replacement) share one dot
    sites = {}
    for c, p in placed.items():
        sites.setdefault(p["name"], []).append(c)

    place_name = {c: p["name"] for c, p in placed.items()}

    def site_label(cams):             # '2D-ibis-RJOG → J24F', or 'Well 2D' by location
        if by_location:
            return place_name[cams[0]]
        return " → ".join([cams[0]] + [(parse_camera(c) or (c, c, c))[2] for c in cams[1:]])

    site_cams = {site_label(cs): cs for cs in sites.values()}
    counts = {site_label(cs): sum(int(cam_counts.get(c, 0)) for c in cs) for cs in sites.values()}
    colors = {site_label(cs): cam_colors[cs[0]] for cs in sites.values()}   # the site's color
    placed = {site_label(cs): placed[cs[0]] for cs in sites.values()}
    nmax = max(list(counts.values()) + [1])
    used = {p["name"] for p in placed.values()}
    others = [p for p in locs.get("points", []) if p["name"] not in used]
    pts = list(placed.values()) + others
    proj = _Proj(sum(p["lat"] for p in pts) / len(pts), sum(p["lon"] for p in pts) / len(pts))
    xy = {c: proj.km(p["lat"], p["lon"]) for c, p in placed.items()}
    oxy = [(p, proj.km(p["lat"], p["lon"])) for p in others]
    photo_error = []                  # set when the satellite tiles can't be fetched

    def basemap(ax, box):
        if photo_error:
            return False
        x0, x1, y0, y1 = box
        (mx0, my0), (mx1, my1) = proj.merc(x0, y0), proj.merc(x1, y1)
        try:
            img, (l, r, b, t) = tiles.image(mx0, mx1, my0, my1, width_px=1400)
        except OSError as e:
            photo_error.append(str(e))
            return False
        (l, b), (r, t) = proj.from_merc(l, b), proj.from_merc(r, t)
        ax.imshow(img, extent=(l, r, b, t), zorder=0, interpolation="bilinear")
        return True

    def size(n):                      # marker area proportional to the count
        return 40 + 900 * n / nmax

    def extent(points, pad, min_span):
        xs, ys = [p[0] for p in points], [p[1] for p in points]
        cx, cy = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2
        hx = max(max(xs) - min(xs), min_span) * (0.5 + pad)
        hy = max(max(ys) - min(ys), min_span) * (0.5 + pad)
        return cx - hx, cx + hx, cy - hy, cy + hy

    def panel(ax, box, labelled, small=()):
        """Cameras in `small` are drawn as plain dots (they have their own close-up)."""
        x0, x1, y0, y1 = box
        ax.set_facecolor(SURFACE)
        on_photo = satellite and basemap(ax, box)
        for _, (x, y) in oxy:
            ax.scatter(x, y, s=22, marker="s", facecolor="none",
                       edgecolor="white" if on_photo else INK2, linewidth=1, zorder=2)
        for c, (x, y) in xy.items():
            n = int(counts.get(c, 0))
            s = 30 if c in small else size(n)
            ax.scatter(x, y, s=s, color=colors[c] if n else SURFACE,
                       edgecolor=colors[c] if not n else SURFACE, linewidth=2, zorder=3)
            fig.camera_hits.append((ax, x, y, s, site_cams[c]))
            if c in labelled:
                ax.annotate(f"{c}\n{n:,}", (x, y), xytext=(math.sqrt(s) / 2 + 4, 0),
                            textcoords="offset points", va="center", fontsize=8.5,
                            color=INK, zorder=4,
                            bbox=dict(boxstyle="square,pad=0.15", facecolor=SURFACE,
                                      edgecolor="none", alpha=0.85))
        ax.set_xlim(x0, x1)
        ax.set_ylim(y0, y1)
        ax.set_aspect("equal", adjustable="box")
        ax.set_xticks([])
        ax.set_yticks([])
        for s in ax.spines.values():
            s.set_color(GRID)
        _scale_bar(ax, x0, x1, y0, y1, on_photo)

    # cameras within ~1.5 km of each other get their own zoomed-in panel
    zooms = [g for g in _clusters(xy, 1.5) if len(g) > 1]
    zoomed = {c for g in zooms for c in g}
    if zooms:
        gs = fig.add_gridspec(1, 1 + len(zooms), width_ratios=[1.4] + [1] * len(zooms))
        ax = fig.add_subplot(gs[0, 0])
    else:
        ax = fig.add_subplot(111)
    box = extent(list(xy.values()) + [q for _, q in oxy], 0.15, 0.5)
    panel(ax, box, set(xy) - zoomed, small=zoomed)
    ax.set_title("Whole study area", loc="left", color=INK2, fontsize=9.5)
    from matplotlib.patches import Rectangle
    for i, g in enumerate(zooms):
        zb = extent([xy[c] for c in g], 0.3, 0.3)
        box_ink = "white" if satellite and not photo_error else INK2
        ax.add_patch(Rectangle((zb[0], zb[2]), zb[1] - zb[0], zb[3] - zb[2], fill=False,
                               edgecolor=box_ink, linestyle="--", linewidth=1, zorder=2))
        label = f"Close-up {i + 1}" if len(zooms) > 1 else "Close-up"
        ax.annotate(label, (zb[0], zb[3]), xytext=(0, 3), textcoords="offset points",
                    fontsize=8, color=box_ink, zorder=5)
        zax = fig.add_subplot(gs[0, 1 + i])
        panel(zax, zb, set(g))
        zax.set_title(f"{label} (dashed box)", loc="left", color=INK2, fontsize=9.5)
    # key: dot size, no-horse ring, wells without a camera
    ref = sorted({nmax, max(1, round(nmax / 2)), max(1, round(nmax / 10))})
    handles = [ax.scatter([], [], s=size(n), color=INK2, alpha=0.5) for n in ref]
    names = [f"{n:,}" for n in ref]
    handles.append(ax.scatter([], [], s=size(0), facecolor="none", edgecolor=INK2, linewidth=2))
    names.append("none")
    if oxy:
        handles.append(ax.scatter([], [], s=22, marker="s", facecolor="none",
                                  edgecolor=INK2, linewidth=1))
        names.append("placemark, no camera")
    ax.legend(handles, names, title=ylabel, frameon=False,
              fontsize=8, title_fontsize=8.5, labelcolor=INK2, loc="upper left",
              bbox_to_anchor=(0, -0.02), ncol=len(handles), borderpad=0.2,
              handletextpad=1.6, columnspacing=1.8)
    fig.suptitle(f"Camera locations: {ylabel.lower()} per "
                 f"{'location' if by_location else 'camera'}{subtitle}", x=0.01,
                 ha="left", color=INK, fontsize=11, fontweight="bold")
    if satellite:
        note = (tiles.ATTRIBUTION if not photo_error else
                "Satellite imagery unavailable (no internet, and this area isn't saved "
                "yet), so a plain map is shown.")
        fig.text(0.995, 0.005, note, ha="right", va="bottom", fontsize=7, color=INK2)


def camera_at(fig, px, py, slop_px=8):
    """Cameras of the map dot under display pixel (px, py), or None.  A dot shared
    by a camera and its replacement returns both, oldest first."""
    best = None
    for ax, x, y, s, cams in getattr(fig, "camera_hits", []):
        dx, dy = ax.transData.transform((x, y))
        if not ax.bbox.contains(dx, dy):              # dot zoomed or panned out of view
            continue
        r = math.sqrt(s) / 2 * fig.dpi / 72 + slop_px
        d = math.hypot(px - dx, py - dy)
        if d <= r and (best is None or d < best[0]):
            best = (d, cams)
    return best[1] if best else None


def draw(fig, chart, ev, all_cams, unit, subtitle="", locs=None, satellite=False,
         by_location=False):
    """Draw one chart onto a matplotlib Figure."""
    fig.clear()
    fig.camera_hits = []          # map dots: (axes, x, y, marker area, cameras), see camera_at
    fig.patch.set_facecolor(SURFACE)
    colors = _cam_colors(all_cams)
    ylabel = "Horse visits" if unit == "visits" else "Horse photos"
    cams = [c for c in all_cams if c in set(ev["camera"])]

    if chart == "Camera map":
        _draw_map(fig, ev, all_cams, unit, subtitle, locs, satellite, by_location)
        fig.tight_layout()
        return

    if ev.empty:
        ax = fig.add_subplot(111)
        ax.axis("off")
        ax.text(0.5, 0.5, "No horse detections in this selection",
                ha="center", va="center", color=INK2, fontsize=12)
        return

    if chart == "Hour of day (all cameras)":
        ax = fig.add_subplot(111)
        t = (ev.assign(h=ev["t"].dt.hour).pivot_table(index="h", columns="camera",
             aggfunc="size", fill_value=0).reindex(range(24), fill_value=0))
        t = t[[c for c in cams if c in t.columns]]
        _stacked(ax, t, colors, range(24))
        ax.set_xticks(range(24))
        ax.set_xticklabels([f"{h:02d}" for h in range(24)])
        ax.set_xlabel("Hour of day (camera clock)", color=INK2)
        _style(ax, f"Horse attendance by hour of day{subtitle}", ylabel)
        if len(cams) > 1:
            ax.legend(frameon=False, fontsize=8.5, ncol=min(6, len(cams)),
                      loc="upper left", labelcolor=INK2)

    elif chart == "Hour of day (per camera)":
        n = len(cams)
        cols = 3 if n > 4 else 2 if n > 1 else 1
        rows = -(-n // cols)
        axes = fig.subplots(rows, cols, sharex=True, sharey=True, squeeze=False)
        for i, cam in enumerate(cams):
            ax = axes[i // cols][i % cols]
            h = ev[ev["camera"] == cam]["t"].dt.hour.value_counts().reindex(range(24), fill_value=0)
            ax.bar(range(24), h.values, 0.85, color=colors[cam])
            _style(ax, f"{cam}  (n={int(h.sum())})", ylabel if i % cols == 0 else "")
            ax.set_xticks(range(0, 24, 3))
        for j in range(n, rows * cols):
            axes[j // cols][j % cols].axis("off")
        fig.suptitle(f"Hour of day by camera{subtitle}", x=0.01, ha="left",
                     color=INK, fontsize=11, fontweight="bold")

    elif chart == "Daily timeline":
        ax = fig.add_subplot(111)
        d = ev.assign(day=ev["t"].dt.normalize())
        days = pd.date_range(d["day"].min(), d["day"].max(), freq="D")
        t = d.pivot_table(index="day", columns="camera", aggfunc="size",
                          fill_value=0).reindex(days, fill_value=0)
        t = t[[c for c in cams if c in t.columns]]
        _stacked(ax, t, colors, t.index, width=0.85)
        ax.set_xlabel("Date", color=INK2)
        _style(ax, f"Horse attendance per day{subtitle}", ylabel)
        fig.autofmt_xdate()
        if len(cams) > 1:
            ax.legend(frameon=False, fontsize=8.5, ncol=min(6, len(cams)),
                      loc="upper left", labelcolor=INK2)

    elif chart == "Camera × hour heatmap":
        ax = fig.add_subplot(111)
        t = (ev.assign(h=ev["t"].dt.hour).pivot_table(index="camera", columns="h",
             aggfunc="size", fill_value=0).reindex(columns=range(24), fill_value=0))
        t = t.reindex(cams)
        im = ax.imshow(t.values, aspect="auto", cmap="Blues", vmin=0)
        ax.set_yticks(range(len(cams)))
        ax.set_yticklabels(cams)
        ax.set_xticks(range(24))
        ax.set_xticklabels([f"{h:02d}" for h in range(24)])
        vmax = t.values.max() or 1
        for r in range(t.shape[0]):
            for c in range(24):
                v = int(t.values[r, c])
                if v:
                    ax.text(c, r, v, ha="center", va="center", fontsize=7,
                            color="white" if v > vmax * 0.55 else INK)
        _style(ax, f"Camera × hour of day{subtitle}", "")
        ax.grid(False)
        ax.set_xlabel("Hour of day (camera clock)", color=INK2)
        fig.colorbar(im, ax=ax, label=ylabel, shrink=0.8)

    elif chart == "Day of week":
        ax = fig.add_subplot(111)
        names = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
        t = (ev.assign(w=ev["t"].dt.dayofweek).pivot_table(index="w", columns="camera",
             aggfunc="size", fill_value=0).reindex(range(7), fill_value=0))
        t = t[[c for c in cams if c in t.columns]]
        _stacked(ax, t, colors, range(7), width=0.7)
        ax.set_xticks(range(7))
        ax.set_xticklabels(names)
        _style(ax, f"Horse attendance by day of week{subtitle}", ylabel)
        if len(cams) > 1:
            ax.legend(frameon=False, fontsize=8.5, ncol=min(6, len(cams)),
                      loc="upper left", labelcolor=INK2)

    fig.tight_layout()


def save_report(lib, df_sel, horse_df, visits, all_cams, unit, label="", locs=None,
                satellite=False):
    """Write every chart (PNG) plus the underlying CSVs to reports/<timestamp>/."""
    stamp = pd.Timestamp.now().strftime("%Y%m%d_%H%M%S")
    out = lib.path("reports", stamp + (f"_{label}" if label else ""))
    os.makedirs(out, exist_ok=True)
    ev = events(horse_df, visits, unit)
    for chart in CHARTS:
        fig = Figure(figsize=(11, 6), dpi=150)
        draw(fig, chart, ev, all_cams, unit, locs=locs, satellite=satellite)
        safe = "".join(ch if ch.isalnum() else "_" for ch in chart).strip("_")
        fig.savefig(os.path.join(out, f"{safe}.png"), facecolor=SURFACE)

    horse_df[["camera", "taken", "fname", "rel_path", "horse_conf", "n_horses",
              "manual"]].sort_values(["camera", "taken"]).to_csv(
        os.path.join(out, "horse_photos.csv"), index=False)
    visits.to_csv(os.path.join(out, "horse_visits.csv"), index=False)
    hourly = (ev.assign(hour=ev["t"].dt.hour).pivot_table(index="hour", columns="camera",
              aggfunc="size", fill_value=0).reindex(range(24), fill_value=0))
    hourly.to_csv(os.path.join(out, f"hourly_{unit}.csv"))
    # effort: days each camera produced any photo at all (rough uptime check)
    eff = (df_sel.assign(day=df_sel["taken"].dt.date).groupby("camera")
           .agg(photos=("id", "size"), days_with_photos=("day", "nunique"),
                first=("taken", "min"), last=("taken", "max")))
    eff["horse_photos"] = horse_df.groupby("camera").size()
    eff["horse_visits"] = visits.groupby("camera").size() if not visits.empty else 0
    eff = eff.fillna(0)
    cams_loc = (locs or {}).get("cameras", {})
    eff["lat"] = [cams_loc[c]["lat"] if c in cams_loc else None for c in eff.index]
    eff["lon"] = [cams_loc[c]["lon"] if c in cams_loc else None for c in eff.index]
    eff.to_csv(os.path.join(out, "camera_summary.csv"))
    return out


# ---------------------------------------------------------------- per-camera stats
STAT_COLUMNS = [
    # key, heading, width (chars)
    ("camera", "Camera", 14),
    ("status", "Status", 9),
    ("last_upload", "Last upload", 11),
    ("newest", "Last photo", 11),
    ("photos", "Photos", 8),
    ("range", "Photo dates", 23),
    ("days", "Days w/ photos", 8),
    ("checked", "Checked", 8),
    ("waiting", "Waiting", 8),
    ("horse_photos", "Horse photos", 8),
    ("horse_pct", "Horse %", 7),
    ("horse_days", "Horse days", 7),
    ("visits", "Visits", 7),
    ("visits_per_day", "Visits/day", 7),
    ("avg_visit", "Avg visit (min)", 8),
    ("long_visit", "Longest (min)", 8),
    ("busiest_hour", "Busiest hour", 8),
    ("to_review", "To review", 7),
    ("first_horse", "First horse", 17),
    ("last_horse", "Last horse", 17),
    ("lat", "Latitude", 10),
    ("lon", "Longitude", 11),
]


def camera_stats(lib, horse_conf, gap_min, cameras=None, start=None, end=None, locs=None,
                 history=None):
    """One dict per camera with photo counts, horse counts, visits, location,
    in-use/replaced status and the first/last horse photo.  Manual review
    decisions override the model."""
    cams_loc = (locs or {}).get("cameras", {})
    history = history or {}
    # when photos were last added (card import or folder index), whatever the date filter
    uploads = dict(lib.db.query("SELECT camera, MAX(imported) FROM photos GROUP BY camera"))
    # newest photo each camera took, whatever the date filter (a gap = card not imported
    # yet, or the camera stopped)
    newest = dict(lib.db.query("SELECT camera, MAX(taken) FROM photos GROUP BY camera"))
    q = lib.db.query
    sql = ("SELECT p.id, p.camera, p.taken, p.fname, p.rel_path, "
           "d.status, m.horse FROM photos p "
           "LEFT JOIN detections d ON d.photo_id=p.id "
           "LEFT JOIN manual m ON m.photo_id=p.id WHERE p.kind='image'")
    allp = pd.DataFrame(q(sql), columns=["id", "camera", "taken", "fname", "rel_path",
                                         "status", "manual"])
    allp["taken"] = pd.to_datetime(allp["taken"])
    allp = filter_df(allp, start, end, None)
    checked = filter_df(load_photos(lib, horse_conf), start, end, None)
    horse = checked[checked["is_horse"]]
    visits = make_visits(horse, gap_min)

    cams = list(cameras or [])
    cams += sorted(set(allp["camera"]) - set(cams))
    cams.sort(key=lambda c: camera_history.is_replaced(history, c))   # replaced ones last
    out = []
    for cam in cams:
        a = allp[allp["camera"] == cam]
        c = checked[checked["camera"] == cam]
        h = horse[horse["camera"] == cam].sort_values("taken")
        v = visits[visits["camera"] == cam] if not visits.empty else visits
        days = a["taken"].dt.date.nunique()
        r = dict(camera=cam, status=camera_history.status(history, cam),
                 last_upload=pd.to_datetime(uploads.get(cam)) if uploads.get(cam) else None,
                 newest=pd.to_datetime(newest.get(cam)) if newest.get(cam) else None,
                 photos=len(a), days=days, checked=len(c),
                 waiting=int(a["status"].isna().sum()),
                 horse_photos=len(h),
                 horse_pct=(100.0 * len(h) / len(c)) if len(c) else None,
                 horse_days=h["taken"].dt.date.nunique(),
                 visits=len(v),
                 visits_per_day=(len(v) / days) if days else None,
                 avg_visit=float(v["minutes"].mean()) if len(v) else None,
                 long_visit=float(v["minutes"].max()) if len(v) else None,
                 busiest_hour=(int(v["start"].dt.hour.mode().iloc[0]) if len(v) else None),
                 to_review=int(((a["status"] == "review") & a["manual"].isna()).sum()),
                 first_photo=a["taken"].min() if len(a) else None,
                 last_photo=a["taken"].max() if len(a) else None,
                 lat=cams_loc[cam]["lat"] if cam in cams_loc else None,
                 lon=cams_loc[cam]["lon"] if cam in cams_loc else None,
                 first=None, last=None)
        if len(h):
            for key, row in (("first", h.iloc[0]), ("last", h.iloc[-1])):
                r[key] = dict(id=int(row["id"]), taken=row["taken"], fname=row["fname"],
                              rel_path=row["rel_path"], conf=row["horse_conf"],
                              manual=row["manual"])
        out.append(r)
    return out


def _fmt_dt(t, fmt="%Y-%m-%d %H:%M"):
    return "" if t is None or pd.isna(t) else t.strftime(fmt)


def stat_cells(r):
    """Text for each STAT_COLUMNS cell of one camera_stats() row."""
    def num(x, nd=0):
        return "–" if x is None else (f"{x:,.{nd}f}" if nd else f"{int(x):,}")
    rng = (f"{_fmt_dt(r['first_photo'], '%Y-%m-%d')} → {_fmt_dt(r['last_photo'], '%Y-%m-%d')}"
           if r["photos"] else "–")
    return dict(
        camera=r["camera"], status=r["status"],
        last_upload=_fmt_dt(r["last_upload"], "%Y-%m-%d") or "–",
        newest=_fmt_dt(r["newest"], "%Y-%m-%d") or "–",
        photos=num(r["photos"]), range=rng,
        days=num(r["days"]),
        checked=num(r["checked"]), waiting=num(r["waiting"]),
        horse_photos=num(r["horse_photos"]),
        horse_pct="–" if r["horse_pct"] is None else f"{r['horse_pct']:.1f}%",
        horse_days=num(r["horse_days"]), visits=num(r["visits"]),
        visits_per_day=num(r["visits_per_day"], 2), avg_visit=num(r["avg_visit"], 1),
        long_visit=num(r["long_visit"], 1),
        busiest_hour="–" if r["busiest_hour"] is None else f"{r['busiest_hour']:02d}:00",
        to_review=num(r["to_review"]),
        first_horse=_fmt_dt(r["first"]["taken"]) if r["first"] else "–",
        last_horse=_fmt_dt(r["last"]["taken"]) if r["last"] else "–",
        lat="–" if r["lat"] is None else f"{r['lat']:.6f}",
        lon="–" if r["lon"] is None else f"{r['lon']:.6f}")


def save_camera_stats(lib, stats):
    """Write the camera statistics table to reports/camera_stats_<timestamp>.csv."""
    rows = []
    for r in stats:
        d = {k: v for k, v in r.items() if k not in ("first", "last")}
        for key in ("first", "last"):
            f = r[key]
            d[f"{key}_horse_time"] = f["taken"] if f else None
            d[f"{key}_horse_file"] = f["rel_path"] if f else None
        rows.append(d)
    out = lib.path("reports", "camera_stats_" + pd.Timestamp.now().strftime("%Y%m%d_%H%M%S") + ".csv")
    os.makedirs(os.path.dirname(out), exist_ok=True)
    pd.DataFrame(rows).to_csv(out, index=False)
    return out
