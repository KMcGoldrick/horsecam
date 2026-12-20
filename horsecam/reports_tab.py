"""Reports tab: build a Word (.docx) report of the cameras, their uploads and results."""
import datetime as dt
import os
import threading
import tkinter as tk
from tkinter import messagebox, ttk

from . import report
from . import settings as S
from .tooltip import tip

UPLOAD_COLS = [
    # key, heading, width (px at text size 1), anchor
    ("n", "#", 40, "e"),
    ("when", "Uploaded", 130, "w"),
    ("camera", "Camera", 150, "w"),
    ("kind", "Type", 150, "w"),
    ("photos", "New photos", 90, "e"),
    ("skipped", "Already in library", 120, "e"),
    ("dates", "Photo dates", 180, "w"),
    ("horse_photos", "Horse photos", 90, "e"),
    ("visits", "Visits", 70, "e"),
    ("waiting", "Not checked yet", 110, "e"),
]

REPORT_HELP = (
    "The Word report has the camera map, then one table with a row per location: "
    "number of uploads, first and last photo date, photos, % with horses and photos with "
    "horses, with a total row. A replaced camera is a footnote on its location. Then one "
    "chart per page: hour of day, hour of day at each location, horses per day, location × "
    "hour, and day of week (photos with horses, by location).\n\n"
    "It uses the horse threshold from the Histograms tab. Saved in the study folder's "
    "reports folder and opened in Word.")


class ReportsTab:
    def __init__(self, app, frame):
        self.app = app
        self.f = frame
        self.worker = None
        self._build()

    def _build(self):
        app, f = self.app, self.f
        k = app._text_scale()
        ctl = ttk.Frame(f)
        ctl.pack(fill="x", padx=8, pady=(8, 2))

        title_help = "Title printed at the top of the report."
        tip(ttk.Label(ctl, text="Title:"), title_help).grid(row=0, column=0, sticky="e")
        self.title_var = tk.StringVar(value=app.s.get("report_title", "Trail-camera horse report"))
        tip(ttk.Entry(ctl, textvariable=self.title_var, width=44), title_help).grid(
            row=0, column=1, columnspan=5, sticky="w", padx=(4, 12), pady=4)

        date_help = ("Only include uploads made between these days (YYYY-MM-DD, inclusive). "
                     "Blank = all uploads. Use it for a report on the latest card swap.")
        self.from_var, self.to_var = tk.StringVar(), tk.StringVar()
        tip(ttk.Label(ctl, text="Uploads from:"), date_help).grid(row=1, column=0, sticky="e")
        tip(ttk.Entry(ctl, textvariable=self.from_var, width=11), date_help).grid(
            row=1, column=1, sticky="w", padx=4, pady=4)
        tip(ttk.Label(ctl, text="To:"), date_help).grid(row=1, column=2, sticky="e")
        tip(ttk.Entry(ctl, textvariable=self.to_var, width=11), date_help).grid(
            row=1, column=3, sticky="w", padx=4, pady=4)
        ttk.Label(ctl, text="(YYYY-MM-DD, blank = all)", style="Hint.TLabel").grid(
            row=1, column=4, sticky="w", padx=(0, 12))
        last_help = "Fill the dates with the day of the most recent upload."
        tip(ttk.Button(ctl, text="Latest uploads only", command=self._latest_only),
            last_help).grid(row=1, column=5, sticky="w", padx=4)
        tip(ttk.Button(ctl, text="All uploads", command=self._all_uploads),
            "Clear the dates so the report covers every upload.").grid(
            row=1, column=6, sticky="w", padx=4)

        self.sat_var = tk.BooleanVar(value=bool(app.s.get("map_satellite", True)))
        tip(ttk.Checkbutton(ctl, text="Satellite image on map", variable=self.sat_var),
            "Put the Esri satellite image behind the map (needs internet the first time an "
            "area is shown).").grid(row=2, column=1, columnspan=3, sticky="w", padx=4)
        self.settings_note = tk.StringVar()
        tip(ttk.Label(ctl, textvariable=self.settings_note, style="Hint.TLabel"),
            "Change these on the Histograms tab.").grid(row=2, column=5, columnspan=3,
                                                         sticky="w", padx=4)

        b = ttk.Frame(f)
        b.pack(fill="x", padx=8)
        self.btn_make = ttk.Button(b, text="Create Word report", style="Accent.TButton",
                                   command=self.make_report)
        tip(self.btn_make, REPORT_HELP).pack(side="left", padx=6, pady=4)
        tip(ttk.Button(b, text="Refresh list", command=self.refresh),
            "Reread the list of uploads below.").pack(side="left", padx=6, pady=4)
        from .app import open_folder
        tip(ttk.Button(b, text="Open reports folder",
                       command=lambda: app.lib and open_folder(app.lib.path("reports"))),
            "Open the folder where reports are saved.").pack(side="left", padx=6, pady=4)
        self.note = tk.StringVar()
        ttk.Label(b, textvariable=self.note, style="Hint.TLabel").pack(side="left", padx=12)

        self.pending_var = tk.StringVar()
        self.pending_lbl = ttk.Label(f, textvariable=self.pending_var, justify="left",
                                     wraplength=int(1000 * k))
        self.pending_lbl.pack(fill="x", padx=14, pady=(2, 4))
        self.pending_detail = ""
        tip(self.pending_lbl, lambda: self.pending_detail)

        lf = ttk.LabelFrame(f, text="Uploads (each card import or folder index)")
        lf.pack(fill="both", expand=True, padx=8, pady=(4, 8))
        cols = [c[0] for c in UPLOAD_COLS]
        self.tree = ttk.Treeview(lf, columns=cols, show="headings", selectmode="none")
        for key, heading, width, anchor in UPLOAD_COLS:
            self.tree.heading(key, text=heading)
            self.tree.column(key, width=int(width * k), minwidth=30, anchor=anchor,
                             stretch=key == "dates")
        ys = ttk.Scrollbar(lf, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=ys.set)
        ys.pack(side="right", fill="y")
        self.tree.pack(fill="both", expand=True)
        tip(self.tree, "Every upload in the study, oldest first. An upload is one card "
                       "imported, or photos already on the drive indexed in place, for one "
                       "camera. The report's tables are built from this list.")

    # ------------------------------------------------------------------ inputs
    def _inputs(self):
        app = self.app
        hc = float(app.hc_var.get())
        gap = float(app.gap_var.get())
        start = self.from_var.get().strip() or None
        end = self.to_var.get().strip() or None
        for d in (start, end):
            if d:
                dt.date.fromisoformat(d)
        return hc, gap, start, end

    def _latest_only(self):
        if not self.app.lib:
            return
        last = self.app.lib.db.scalar("SELECT MAX(imported) FROM photos")
        if last:
            day = str(last)[:10]
            self.from_var.set(day)
            self.to_var.set(day)
            self.refresh()

    def _all_uploads(self):
        self.from_var.set("")
        self.to_var.set("")
        self.refresh()

    # ------------------------------------------------------------------ list
    def refresh(self):
        app = self.app
        self.tree.delete(*self.tree.get_children())
        if not app.lib:
            self.note.set("No study folder yet — choose one on the Import tab.")
            return
        try:
            hc, gap, start, end = self._inputs()
        except ValueError as e:
            messagebox.showerror("Reports", f"Check the inputs: {e}")
            return
        self.settings_note.set(f"Horse threshold {hc:g}")
        import pandas as pd
        ups = report.uploads(app.lib, horse_conf=hc, gap_min=gap)
        shown = 0
        for u in ups:
            inside = ((not start or u["when"] >= pd.Timestamp(start)) and
                      (not end or u["when"] < pd.Timestamp(end) + pd.Timedelta(days=1)))
            dates = (f"{u['first_photo']:%Y-%m-%d} → {u['last_photo']:%Y-%m-%d}"
                     if u["first_photo"] is not None and not pd.isna(u["first_photo"]) else "–")
            vals = dict(n=u["n"], when=f"{u['when']:%Y-%m-%d %H:%M}", camera=u["camera"],
                        kind=u["kind"], photos=f"{u['photos']:,}",
                        skipped="–" if u["skipped"] is None else f"{u['skipped']:,}",
                        dates=dates, horse_photos=f"{u['horse_photos']:,}",
                        visits=f"{u['visits']:,}", waiting=f"{u['waiting']:,}")
            self.tree.insert("", "end", values=[vals[c[0]] for c in UPLOAD_COLS],
                             tags=() if inside else ("out",))
            shown += inside
        self.tree.tag_configure("out", foreground="#9a9893")
        cams = len({u["camera"] for u in ups})
        self.note.set(f"{len(ups)} uploads from {cams} cameras · {shown} in the report"
                      + ("" if shown == len(ups) else " (greyed rows are left out)"))
        self._show_pending(self.pending())

    # ------------------------------------------------------------------ pending
    def pending(self):
        """(key, detail, count) for everything that would leave the report incomplete.
        Photo checking running in the background is covered by the unchecked count."""
        app = self.app
        items = []
        if app.busy() and app.job_kind != "check":
            what = {"import": "card import running", "merge": "camera move running",
                    "index": "indexing running", "scan": "card scan running"
                    }.get(app.job_kind, "a job running")
            items.append(("busy", what, None))
        if app.waiting_row.winfo_manager():
            items.append(("card", "a card not imported yet", None))
        return items + report.pending_items(app.lib, app.s["cameras"], app.locs)

    def _show_pending(self, items):
        if items:
            self.summary = report.pending_summary(self.app.lib, items)
            self.pending_var.set(f"⚠ {self.summary}  (hover for details)")
            self.pending_detail = "\n\n".join("• " + t[0].upper() + t[1:] for _, t, _ in items)
            self.pending_lbl.configure(style="CardWhen.TLabel")
        else:
            self.summary = ""
            self.pending_var.set("✓ Nothing pending")
            self.pending_detail = ("Every photo is checked and reviewed, every camera has a "
                                   "location, and no card is waiting.")
            self.pending_lbl.configure(style="TLabel")

    # ------------------------------------------------------------------ report
    def make_report(self):
        app = self.app
        if not app.need_lib():
            return
        if self.worker and self.worker.is_alive():
            messagebox.showinfo("Reports", "A report is already being made.")
            return
        try:
            hc, gap, start, end = self._inputs()
        except ValueError as e:
            messagebox.showerror("Reports", f"Check the inputs: {e}")
            return
        items = self.pending()
        self._show_pending(items)
        if app.busy() and app.job_kind not in ("check", None):
            messagebox.showinfo("Reports", f"Wait for the {items[0][1].replace(' running', '')} "
                                "to finish, then make the report.")
            return
        if items and not messagebox.askyesno(
                "Reports", f"{self.summary[0].upper()}{self.summary[1:]}.\n\n"
                "Make the report anyway? This will be noted at the top of the report.",
                icon="warning"):
            return
        pending = self.summary
        title = self.title_var.get().strip() or "Trail-camera horse report"
        app.s["report_title"] = title
        S.save(app.s)
        stamp = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
        out = app.lib.path("reports", f"HorseCam_report_{stamp}.docx")
        args = dict(cameras=list(app.s["cameras"]), locs=app.locs, history=app.history,
                    horse_conf=hc, gap_min=gap, title=title, start=start, end=end,
                    unit=app.unit_var.get(), satellite=self.sat_var.get(), pending=pending)
        self.result = None
        self.btn_make.configure(state="disabled")
        self.note.set("Making the report…")

        def say(done, total, msg=""):
            self.msg = msg

        def job():
            try:
                self.result = ("ok", report.build(app.lib, out, progress=say, **args))
            except Exception as e:  # shown in the tab and the log
                import traceback
                self.result = ("error", e, traceback.format_exc())

        self.msg = "Making the report…"
        self.worker = threading.Thread(target=job, daemon=True)
        self.worker.start()
        self.f.after(200, self._wait)

    def _wait(self):
        if self.worker.is_alive():
            self.note.set(self.msg)
            self.f.after(200, self._wait)
            return
        self.btn_make.configure(state="normal")
        res = self.result
        if res and res[0] == "ok":
            r = res[1]
            self.note.set(f"Saved {os.path.basename(r['path'])} · {r['uploads']} uploads · "
                          f"{r['locations']} locations · {r['horse_photos']:,} photos with horses")
            self.app.log(f"Word report saved: {r['path']}")
            from .cameras_tab import open_file
            open_file(r["path"])
        else:
            self.note.set("The report could not be made — see the log below.")
            self.app.log("Report failed:\n" + (res[2] if res else "unknown error"))
            messagebox.showerror("Reports", f"The report could not be made: "
                                            f"{res[1] if res else 'unknown error'}")
