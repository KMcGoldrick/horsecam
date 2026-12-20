"""Cameras tab: statistics per camera plus the first and last horse photo."""
import datetime as dt
import numbers
import os
import subprocess
import sys
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk

import pandas as pd

from . import analysis, camera_history, locations, unknown_cameras
from . import settings as S
from .tooltip import tip

THUMB_W, THUMB_H = 400, 300          # at text size 1.0; grows with the text size

COLUMN_HELP = (
    "One row per camera. Click a row to see its first and last horse photo. Click a "
    "column heading to sort by it; click it again to reverse.\n\n"
    "• Last upload — the day this camera's photos were last added (card imported or "
    "folder indexed). Not affected by the From/To dates.\n"
    "• Last photo — the date of the newest photo this camera took. An old date means "
    "its latest card hasn't been imported yet, or the camera stopped. Not affected by "
    "the From/To dates.\n"
    "• Photos / Photo dates / Days w/ photos — every photo in the catalog, its date range, "
    "and how many days the camera took at least one photo (a gap = camera down).\n"
    "• Checked / Waiting — photos the horse detector has / hasn't looked at yet.\n"
    "• Horse photos / Horse % — photos counted as horses (your review decisions win), and "
    "the share of checked photos.\n"
    "• Horse days — days with at least one horse photo.\n"
    "• Visits, Visits/day — bursts of horse photos grouped by the visit gap; per day the "
    "camera was taking photos.\n"
    "• Avg / Longest (min) — length of a visit from first to last photo.\n"
    "• Busiest hour — hour of day with the most visits.\n"
    "• To review — photos in the review folder you haven't decided on yet.\n"
    "• First / Last horse — date and time of the earliest and latest horse photo.\n"
    "• Latitude / Longitude — from the KMZ loaded with 'Load locations (KMZ)…'.\n"
    "• Status — in-use, replaced (swapped for a new camera), or unknown (a card whose "
    "camera isn't known yet; see 'Unknown camera is…'). Click a camera to see "
    "the swap date above its photos.")


REVIEW_HELP = (
    "Record your review of the model's calls (the 'To review' column shows what's left).\n\n"
    "• <camera>\\review\\ — uncertain photos, with the candidate in a yellow box. Move "
    "each into review\\yes\\ or review\\no\\.\n"
    "• <camera>\\horses\\ — photos the model is confident about. Found a wrong one? Move "
    "it into horses\\_not_horse\\.\n"
    "• Then press this button. Your calls override the model in every chart.\n\n"
    "'Open camera folder' takes you to the selected camera's folders.")


def horse_preview(lib, path, photo_id, w, h):
    """The photo shrunk to fit w×h, with the model's horse boxes drawn in yellow."""
    import json
    from PIL import Image, ImageDraw, ImageOps
    im = Image.open(path)
    full = im.size                        # boxes are in full-size pixels
    im.draft("RGB", (w * 2, h * 2))       # fast reduced JPEG decode
    im.load()
    sx, sy = im.size[0] / full[0], im.size[1] / full[1]
    if im.mode != "RGB":
        im = im.convert("RGB")
    row = lib.db.query("SELECT boxes FROM detections WHERE photo_id=?", (photo_id,))
    boxes = json.loads(row[0][0]) if row and row[0][0] else []
    dr = ImageDraw.Draw(im)
    lw = max(2, im.size[0] // 300)
    for x1, y1, x2, y2, *_ in boxes:
        dr.rectangle([x1 * sx, y1 * sy, x2 * sx, y2 * sy], outline="#ffd400", width=lw)
    im = ImageOps.exif_transpose(im)
    im.thumbnail((w, h))
    return im


def show_in_folder(path):
    if os.name == "nt":
        subprocess.Popen(["explorer", "/select,", os.path.normpath(path)])
    elif sys.platform == "darwin":
        subprocess.Popen(["open", "-R", path])
    else:
        subprocess.Popen(["xdg-open", os.path.dirname(path)])


def open_file(path):
    if os.name == "nt":
        os.startfile(path)
    elif sys.platform == "darwin":
        subprocess.Popen(["open", path])
    else:
        subprocess.Popen(["xdg-open", path])


class CamerasTab:
    def __init__(self, app, frame):
        self.app = app
        self.f = frame
        self.stats = []
        self.by_cam = {}
        self._imgs = {}            # keep PhotoImage references alive
        self._build()

    # ------------------------------------------------------------------ layout
    def _build(self):
        app, f = self.app, self.f
        ctl = ttk.Frame(f)
        ctl.pack(fill="x", padx=8, pady=(8, 2))
        hc_help = ("Confidence (0–1) needed to count a photo as a horse. Shared with the "
                   "Histograms tab. Your review decisions always win.")
        gap_help = ("Horse photos from one camera closer together than this many minutes "
                    "count as one visit. Shared with the Histograms tab.")
        date_help = ("Only count photos between these days (YYYY-MM-DD). Blank = all. "
                     "Shared with the Histograms tab.")
        for col, (label, var, width, h) in enumerate((
                ("Horse threshold:", app.hc_var, 6, hc_help),
                ("Visit gap (min):", app.gap_var, 6, gap_help),
                ("From:", app.from_var, 11, date_help),
                ("To:", app.to_var, 11, date_help))):
            tip(ttk.Label(ctl, text=label), h).grid(row=0, column=2 * col, sticky="e", padx=(8, 2))
            tip(ttk.Entry(ctl, textvariable=var, width=width), h).grid(
                row=0, column=2 * col + 1, sticky="w", padx=(0, 6), pady=4)

        b = ttk.Frame(f)
        b.pack(fill="x", padx=8)
        tip(ttk.Button(b, text="Refresh", command=self.refresh, style="Accent.TButton"),
            "Recalculate the statistics with the threshold, visit gap and dates above.").pack(
            side="left", padx=6, pady=4)
        tip(ttk.Button(b, text="Latest horses…", style="Accent.TButton",
                       command=self.latest_horses),
            "Open a window with the newest horse photo from every camera side by side, with "
            "its date and how long ago it was (whole study, whatever the dates above)."
            ).pack(side="left", padx=6, pady=4)
        tip(ttk.Button(b, text="Save table (CSV)", command=self.save_csv),
            "Save this table, including the first/last horse photo file names, to the "
            "study folder's reports folder and open it.").pack(side="left", padx=6, pady=4)
        tip(ttk.Button(b, text="Open camera folder", command=self.open_cam_folder),
            "Open the selected camera's folder in File Explorer.").pack(side="left", padx=6, pady=4)
        b = ttk.Frame(f)              # second row: managing cameras
        b.pack(fill="x", padx=8)
        tip(ttk.Button(b, text="Load locations (KMZ)…", command=self.load_locations),
            "Read camera locations from a Google Earth .kmz or .kml file. A camera gets the "
            "location of the placemark with the same code, e.g. camera '3E-Seep&Dig-GTMD' "
            "↔ placemark 'Well 3E'. Load the file again after you change it in Google Earth."
            ).pack(side="left", padx=6, pady=4)
        tip(ttk.Button(b, text="Apply my review", command=lambda: app._when_free(app.apply_review)),
            REVIEW_HELP).pack(
            side="left", padx=6, pady=4)
        tip(ttk.Button(b, text="Replace camera…", command=self.replace_camera),
            "Swapped a camera for a new one? Select the old camera, then enter the new "
            "camera's last 4 serial characters and the swap date. A new camera folder is made "
            "(same designator and descriptor, new serial); the old camera's photos stay where "
            "they are.").pack(side="left", padx=6, pady=4)
        tip(ttk.Button(b, text="Unknown camera is…", command=self.merge_unknown),
            "Select an unknown camera (Unknown-1, …), then choose which real camera it was. "
            "Its photos are moved and renamed into that camera, keeping every horse, people "
            "and animal result and your review decisions, and the unknown camera is removed."
            ).pack(side="left", padx=6, pady=4)
        tip(ttk.Button(b, text="Find unknown locations…", command=self.identify_unknowns),
            "Work out which location each unknown camera was at: rules out locations whose "
            "camera was taking its own photos at the time, matches the new card's first photo "
            "to an old card's last photo, compares the views, and shows the photos side by "
            "side. Nothing is moved until you confirm.").pack(side="left", padx=6, pady=4)
        self.note = tk.StringVar()
        ttk.Label(b, textvariable=self.note, style="Hint.TLabel").pack(side="left", padx=12)

        # table
        tf = ttk.Frame(f)
        tf.pack(fill="x", padx=8, pady=4)
        cols = [c[0] for c in analysis.STAT_COLUMNS]
        self.tree = ttk.Treeview(tf, columns=cols, show="headings", height=6,
                                 selectmode="browse")
        from tkinter import font as tkfont
        bold = tkfont.nametofont("HCBold")
        self.sort_key, self.sort_desc = None, False      # None: the usual camera order
        for key, heading, width in analysis.STAT_COLUMNS:
            self.tree.heading(key, text=heading, command=lambda k=key: self.sort_by(k))
            px = max(self._px(width), bold.measure(heading) + 24)
            self.tree.column(key, width=px, minwidth=40, stretch=False,
                             anchor="w" if key in ("camera", "range") else "e")
        xs = ttk.Scrollbar(tf, orient="horizontal", command=self.tree.xview)
        self.tree.configure(xscrollcommand=xs.set)
        self.tree.pack(fill="x")
        xs.pack(fill="x")
        tip(self.tree, COLUMN_HELP)
        self.tree.bind("<<TreeviewSelect>>", lambda e: self.show_detail())

        # first / last horse photo
        self.detail = ttk.LabelFrame(f, text="First and last horse photo")
        self.detail.pack(fill="both", expand=True, padx=8, pady=(4, 8))
        self.cards = {}
        self._resize_job = None
        self.detail.bind("<Configure>", self._on_resize, add="+")
        for i, key in enumerate(("first", "last")):
            c = ttk.Frame(self.detail)
            c.grid(row=0, column=i, sticky="nsew", padx=10, pady=6)
            self.detail.columnconfigure(i, weight=1, uniform="cards")
            title = ttk.Label(c, text="First horse" if key == "first" else "Last horse",
                              style="CardTitle.TLabel")
            title.pack(anchor="w")
            when = tk.StringVar(value="–")
            ttk.Label(c, textvariable=when, style="CardWhen.TLabel").pack(anchor="w")
            info = tk.StringVar()
            ttk.Label(c, textvariable=info, style="Hint.TLabel", justify="left").pack(anchor="w")
            row = ttk.Frame(c)
            row.pack(anchor="w", pady=(4, 0))
            img = ttk.Label(c, anchor="center")
            img.pack(anchor="w", pady=4)
            bo = ttk.Button(row, text="Open photo", command=lambda k=key: self._open(k))
            bo.pack(side="left")
            bs = ttk.Button(row, text="Show in folder", command=lambda k=key: self._reveal(k))
            bs.pack(side="left", padx=6)
            word = "earliest" if key == "first" else "latest"
            tip(title, f"The {word} photo from this camera that counts as a horse "
                       "(model or your review), within the dates above.")
            tip(img, "Yellow boxes show where the model found the horse(s). Click 'Open "
                     "photo' to see it full size.")
            tip(bo, "Open the full-size photo in your picture viewer.")
            tip(bs, "Open File Explorer with this photo selected.")
            self.cards[key] = dict(when=when, info=info, img=img, path=None)

    def _px(self, chars):
        from tkinter import font as tkfont
        return int(chars * tkfont.nametofont("TkDefaultFont").measure("0") + 16)

    # ------------------------------------------------------------------ sorting
    @staticmethod
    def _sort_value(r, key):
        """The real value behind a cell (numbers and dates, not their text)."""
        if key == "range":
            return r["first_photo"]
        if key in ("first_horse", "last_horse"):
            h = r["first" if key == "first_horse" else "last"]
            return h["taken"] if h else None
        return r.get(key)

    def sort_by(self, key):
        """Heading click: sort by that column; click again to reverse."""
        if key == self.sort_key:
            self.sort_desc = not self.sort_desc
        else:
            sample = next((v for v in (self._sort_value(r, key) for r in self.stats)
                           if v is not None), None)
            self.sort_key = key
            self.sort_desc = isinstance(sample, numbers.Real)   # numbers: biggest first
        self._fill()

    def _fill(self):
        """Put self.stats in the table, in the chosen order."""
        rows = list(self.stats)
        if self.sort_key:
            def k(r):
                v = self._sort_value(r, self.sort_key)
                if v is None or (not isinstance(v, str) and pd.isna(v)):
                    return None
                return v.lower() if isinstance(v, str) else v
            have = [r for r in rows if k(r) is not None]
            have.sort(key=k, reverse=self.sort_desc)
            rows = have + [r for r in rows if k(r) is None]      # blanks always last
            self.stats = rows                                    # CSV follows the table
        for key, heading, _ in analysis.STAT_COLUMNS:
            arrow = (" ▼" if self.sort_desc else " ▲") if key == self.sort_key else ""
            self.tree.heading(key, text=heading + arrow)
        keep = self.tree.selection()
        self.tree.delete(*self.tree.get_children())
        for r in rows:
            cells = analysis.stat_cells(r)
            self.tree.insert("", "end", iid=r["camera"],
                             values=[cells[c[0]] for c in analysis.STAT_COLUMNS])
        self.tree.configure(height=max(3, min(8, len(rows))))
        if keep and keep[0] in self.by_cam:
            self.tree.selection_set(keep[0])
            self.tree.see(keep[0])

    # ------------------------------------------------------------------ data
    def refresh(self):
        app = self.app
        if not app.lib:
            self.note.set("No study folder yet — choose one on the Import tab.")
            self.tree.delete(*self.tree.get_children())
            return
        try:
            hc = float(app.hc_var.get())
            gap = float(app.gap_var.get())
            start = app.from_var.get().strip() or None
            end = app.to_var.get().strip() or None
            for d in (start, end):
                if d:
                    dt.date.fromisoformat(d)
        except ValueError as e:
            messagebox.showerror("Cameras", f"Check the inputs: {e}")
            return
        keep = self.tree.selection()
        self.stats = analysis.camera_stats(app.lib, hc, gap, app.s["cameras"], start, end,
                                           locs=app.locs, history=app.history)
        self.by_cam = {r["camera"]: r for r in self.stats}
        self._fill()
        tot_h = sum(r["horse_photos"] for r in self.stats)
        tot_v = sum(r["visits"] for r in self.stats)
        self.note.set(f"{len(self.stats)} cameras · {tot_h:,} horse photos · {tot_v:,} visits")
        sel = keep[0] if keep and keep[0] in self.by_cam else (
            self.stats[0]["camera"] if self.stats else None)
        if sel:
            self.tree.selection_set(sel)
            self.tree.see(sel)
        self.show_detail()

    def select(self, cam):
        """Show `cam`'s row and its first/last horse photos."""
        if not self.stats:
            self.refresh()
        if cam in self.by_cam:
            self.tree.selection_set(cam)
            self.tree.see(cam)
            self.show_detail()

    def _on_resize(self, _e=None):
        if self._resize_job:
            self.f.after_cancel(self._resize_job)
        self._resize_job = self.f.after(250, self._redraw_thumbs)

    def _redraw_thumbs(self):
        self._resize_job = None
        if self.stats and str(self.f) == self.app.nb.select():
            self.show_detail()

    def selected(self):
        s = self.tree.selection()
        return s[0] if s else None

    def show_detail(self):
        cam = self.selected()
        r = self.by_cam.get(cam)
        swap = cam and camera_history.swap_text(self.app.history, cam)
        self.detail.configure(text=(f"{cam} — first and last horse photo" +
                                    (f"   ({swap})" if swap else "")) if cam
                              else "First and last horse photo")
        for key, card in self.cards.items():
            p = r and r[key]
            card["path"] = None
            card["img"].configure(image="", text="")
            if not p:
                card["when"].set("–")
                card["info"].set("No horse photos for this camera yet." if r else "")
                continue
            t = p["taken"]
            card["when"].set(t.strftime("%a %d %b %Y   %H:%M:%S"))
            how = ("your review" if p["manual"] == 1 else
                   f"model {p['conf']:.0%} sure" if p["conf"] is not None else "")
            path = self._find_file(cam, p)
            card["info"].set(f"{p['fname']}   ·   {how}" + ("" if path else "\n(file not found on disk)"))
            card["path"] = path
            if path:
                self._thumb(key, path, p["id"])

    def _find_file(self, cam, p):
        lib = self.app.lib
        for path in (lib.abs(p["rel_path"]), os.path.join(lib.horses_dir(cam), p["fname"])):
            if os.path.isfile(path):
                return path
        return None

    def _thumb(self, key, path, photo_id):
        try:
            from PIL import ImageTk
            k = self.app._text_scale()
            w, h = int(THUMB_W * k), int(THUMB_H * k)
            # shrink to the space left in the window
            self.f.update_idletasks()
            lbl = self.cards[key]["img"]
            card = lbl.master
            avail_h = (self.detail.winfo_rooty() + self.detail.winfo_height()
                       - lbl.winfo_rooty() - 12)
            avail_w = card.winfo_width() - 4
            if avail_h > 60:
                h = min(h, avail_h)
            if avail_w > 60:
                w = min(w, avail_w)
            ph = ImageTk.PhotoImage(horse_preview(self.app.lib, path, photo_id, w, h))
            self._imgs[key] = ph
            self.cards[key]["img"].configure(image=ph)
        except Exception as e:                       # unreadable file, PIL missing, …
            self.cards[key]["img"].configure(image="", text=f"(can't show preview: {e})")

    # ------------------------------------------------------------------ buttons
    def _open(self, key):
        p = self.cards[key]["path"]
        if p:
            open_file(p)

    def _reveal(self, key):
        p = self.cards[key]["path"]
        if p:
            show_in_folder(p)

    def open_cam_folder(self):
        cam = self.selected()
        if cam and self.app.lib:
            d = self.app.lib.cam_dir(cam)
            if os.path.isdir(d):
                open_file(d)

    def load_locations(self):
        app = self.app
        if not app.need_lib():
            return
        prev = (app.locs or {}).get("source", "")
        path = filedialog.askopenfilename(
            title="Choose the Google Earth file with the camera locations",
            filetypes=[("Google Earth", "*.kmz *.kml"), ("All files", "*.*")],
            initialdir=os.path.dirname(prev) if prev else None)
        if not path:
            return
        cams = list(app.s["cameras"])
        cams += [c for c in app.lib.cameras_in_db() if c not in cams]
        try:
            app.locs = locations.import_file(app.lib, path, cams)
        except Exception as e:
            messagebox.showerror("Camera locations", f"Couldn't read {path}:\n{e}")
            return
        found = app.locs["cameras"]
        missing = [c for c in cams if c not in found]
        app.log(f"Camera locations loaded from {path}: {len(found)} of {len(cams)} cameras "
                f"matched" + (f"; no placemark for {', '.join(missing)}" if missing else ""))
        if missing:
            messagebox.showwarning(
                "Camera locations",
                f"{len(found)} of {len(cams)} cameras found a location.\n\nNo placemark "
                f"matched: {', '.join(missing)}\n\nName the placemark with the camera's code "
                "(e.g. 'Well 3E' for '3E-…') and load the file again.")
        self.refresh()

    def replace_camera(self):
        app = self.app
        if not app.need_lib():
            return
        old = self.selected()
        if not old:
            messagebox.showinfo("Replace camera", "Select the camera that was replaced first.")
            return
        if camera_history.is_replaced(app.history, old):
            messagebox.showinfo("Replace camera", f"{old} is already marked as replaced "
                                f"({camera_history.swap_text(app.history, old)}).")
            return
        serial = simpledialog.askstring(
            "Replace camera", f"Replacing  {old}\n\nLast 4 characters of the NEW camera's "
            "serial number:", parent=self.f)
        if not serial:
            return
        try:
            new = camera_history.replacement_name(old, serial.strip())
        except ValueError as e:
            messagebox.showerror("Replace camera", str(e))
            return
        on = simpledialog.askstring(
            "Replace camera", "Date the new camera went out (YYYY-MM-DD):",
            initialvalue=dt.date.today().isoformat(), parent=self.f)
        if not on:
            return
        try:
            on = dt.date.fromisoformat(on.strip()).isoformat()
        except ValueError:
            messagebox.showerror("Replace camera", "Enter the date as YYYY-MM-DD.")
            return
        if not messagebox.askyesno(
                "Replace camera",
                f"{old}  →  {new}\nswapped on {on}\n\n"
                f"• A new camera folder {new} is made.\n"
                f"• {old} keeps its photos and is marked as replaced.\n"
                "• Cards with photos after the swap date should go to the new camera; the "
                "import will warn if the dates don't fit.\n\nGo ahead?"):
            return
        try:
            camera_history.replace(app.lib, app.history, old, serial.strip(), on)
        except (ValueError, OSError) as e:
            messagebox.showerror("Replace camera", str(e))
            return
        cams = app.s["cameras"]
        if new not in cams:
            cams.insert(cams.index(old) + 1 if old in cams else len(cams), new)
        S.save(app.s)
        app._cameras_changed()
        app.log(f"Camera replaced: {old} → {new} on {on}")
        self.refresh()
        self.tree.selection_set(new)

    def merge_unknown(self, unk=None, target=None, after=None):
        app = self.app
        if not app.need_lib():
            return
        unk = unk or self.selected()
        if not unknown_cameras.is_unknown(unk):
            messagebox.showinfo("Unknown camera", "Select an unknown camera (Unknown-1, …) in "
                                "the table first.")
            return
        real = [c for c in app.s["cameras"] if not unknown_cameras.is_unknown(c)]
        q = app.lib.db.query
        n, first, last = q("SELECT COUNT(*), MIN(taken), MAX(taken) FROM photos WHERE camera=?",
                           (unk,))[0]
        target = target or self._ask_camera(unk, real, n, first, last)
        if not target:
            return
        overlap = app.lib.db.scalar(
            "SELECT COUNT(*) FROM photos WHERE camera=? AND taken BETWEEN ? AND ?",
            (target, first, last)) if n else 0
        warn = (f"\n\n⚠ {target} already has {overlap:,} photos from the same days "
                f"({(first or '')[:10]} → {(last or '')[:10]}). One camera can't take two "
                "sets of photos at once, so check this is the right camera."
                if overlap else "")
        if not messagebox.askyesno(
                "Unknown camera",
                f"Move all {n:,} photos of {unk} into {target}?\n\n"
                f"• Files move to {target}\\photos\\… and are renamed {target}_…\n"
                "• Horse, people and animal results and your review decisions are kept.\n"
                f"• {unk} is removed afterwards." + warn,
                icon="warning" if overlap else "question"):
            return
        lib = app.lib

        def job():
            return unknown_cameras.merge(lib, unk, target, app.progress, app.stop, app.log)

        def done(st):
            app.log(f"{unk} → {target}: {st['moved']:,} photos moved, {st['failed']} failed. "
                    f"Log: {st['log']}")
            if st["failed"]:
                messagebox.showwarning("Unknown camera", f"{st['failed']} photos could not be "
                                       f"moved; {unk} is kept for now. See:\n{st['log']}")
            elif not lib.db.scalar("SELECT COUNT(*) FROM photos WHERE camera=?", (unk,)):
                app.s["cameras"] = [c for c in app.s["cameras"] if c != unk]
                S.save(app.s)
                app._cameras_changed()
            self.refresh()
            self.select(target)
            if after:
                after()

        app._when_free(lambda: app.run_bg(job, done, f"Moving {unk} into {target}…",
                                          kind="merge"))

    def identify_unknowns(self):
        if self.app.need_lib():
            from .identify_window import IdentifyWindow
            IdentifyWindow(self.app)

    def _ask_camera(self, unk, cams, n, first, last):
        """Small dialog: which real camera was `unk`?  Returns the name or None."""
        d = tk.Toplevel(self.f)
        d.title("Unknown camera is…")
        d.transient(self.f.winfo_toplevel())
        d.resizable(False, False)
        box = ttk.Frame(d, padding=14)
        box.pack(fill="both", expand=True)
        ttk.Label(box, text=f"{unk}:  {n:,} photos,  {(first or '–')[:10]} → {(last or '–')[:10]}"
                  "\n\nWhich camera took these photos?", justify="left").pack(anchor="w")
        var = tk.StringVar()
        ttk.Combobox(box, textvariable=var, values=cams, state="readonly", width=28).pack(
            anchor="w", pady=10)
        out = []
        row = ttk.Frame(box)
        row.pack(anchor="e")
        ttk.Button(row, text="Cancel", command=d.destroy).pack(side="right")
        ttk.Button(row, text="OK", style="Accent.TButton",
                   command=lambda: var.get() and (out.append(var.get()), d.destroy())).pack(
            side="right", padx=8)
        d.bind("<Escape>", lambda e: d.destroy())
        d.grab_set()
        d.wait_window()
        return out[0] if out else None

    def latest_horses(self):
        if self.app.need_lib():
            from .latest_window import LatestHorsesWindow
            LatestHorsesWindow(self.app)

    def save_csv(self):
        if not self.app.need_lib():
            return
        if not self.stats:
            self.refresh()
        out = analysis.save_camera_stats(self.app.lib, self.stats)
        self.app.log(f"Camera table saved: {out}")
        open_file(out)
