"""'Which location was each unknown camera?' — evidence for placing Unknown-1, …"""
import threading
import tkinter as tk
from tkinter import messagebox, ttk

from . import identify
from .cameras_tab import open_file, show_in_folder
from .tooltip import tip

INTRO = ("For each unknown camera: the locations it could have been at, with the evidence. "
         "Locations whose camera was taking its own photos at the same time are ruled out "
         "(one camera per location). A new card's first photo is usually a hand on the lens "
         "a few minutes after the old card's last photo. Compare the photos by eye, then "
         "assign the unknown camera. Nothing is moved until you confirm.")

CAND_COLS = [
    # key, heading, width, anchor
    ("site", "Location", 90, "w"),
    ("camera", "Camera then", 150, "w"),
    ("old_last", "Old card's last photo", 140, "w"),
    ("gap", "Gap to first photo", 110, "e"),
    ("scene", "Looks alike", 80, "e"),
    ("fit", "Fit", 60, "e"),
    ("notes", "Notes", 420, "w"),
]

COL_HELP = (
    "Location: the site designator (and map placemark).\n"
    "Camera then: the camera at that location on the unknown's first day.\n"
    "Old card's last photo: that location's newest photo before the unknown started.\n"
    "Gap: time from that photo to the unknown's first photo. Minutes = a card swap.\n"
    "Looks alike: how much the unknown's photos look like this location's photos "
    "(1.00 = as alike as the location's own photos; 0.65+ = confident).\n"
    "Fit: looks alike plus a bonus for a short gap. The best overall fit uses this.")


class IdentifyWindow(tk.Toplevel):
    def __init__(self, app):
        super().__init__(app)
        self.app = app
        self.title("Which location was each unknown camera?")
        self.transient(app)
        self._imgs = []
        self.res = None
        k = app._text_scale()
        self.k = k
        self.tw = int(min(330 * k, (self.winfo_screenwidth() - 80) / 4 - 16))
        self.th = self.tw * 9 // 16
        self.body = ttk.Frame(self, padding=10)
        self.body.pack(fill="both", expand=True)
        self.wait = tk.StringVar(value="Comparing the unknown cameras with each location…")
        ttk.Label(self.body, textvariable=self.wait).pack(anchor="w", pady=20)
        self.configure(cursor="watch")
        self.bind("<Escape>", lambda e: self.destroy())

        lib, cams, hist, locs = app.lib, list(app.s["cameras"]), app.history, app.locs

        self.msg = None

        def say(done, total, msg=""):
            self.msg = msg or self.msg           # read by _poll on the Tk thread

        def job():
            try:
                self.res = ("ok", identify.analyse(lib, cams, hist, locs, progress=say))
            except Exception as e:  # shown in the window
                import traceback
                self.res = ("error", e, traceback.format_exc())

        self.worker = threading.Thread(target=job, daemon=True)
        self.worker.start()
        self.after(200, self._poll)

    def _poll(self):
        if not self.winfo_exists():
            return
        if self.worker.is_alive():
            if self.msg:
                self.wait.set(self.msg)
            self.after(200, self._poll)
            return
        self.configure(cursor="")
        for w in self.body.winfo_children():
            w.destroy()
        if self.res[0] != "ok":
            self.app.log("Identify unknown cameras failed:\n" + self.res[2])
            ttk.Label(self.body, text=f"Couldn't compare the cameras: {self.res[1]}").pack()
            return
        self._build(self.res[1])

    # ------------------------------------------------------------------ layout
    def _build(self, res):
        b = self.body
        if not res["unknowns"]:
            ttk.Label(b, text="There are no unknown cameras.").pack(anchor="w", pady=10)
            return
        ttk.Label(b, text=INTRO, style="Hint.TLabel", wraplength=int(4 * self.tw + 40),
                  justify="left").pack(anchor="w")

        # best overall fit
        names = {c["site"]: c for u in res["unknowns"] for c in u["candidates"]}
        fit = ttk.LabelFrame(b, text="Best overall fit (a suggestion: check the photos)")
        fit.pack(fill="x", pady=(8, 4))
        lines = []
        for unk, site in res["best"]:
            if site:
                c = names[site]
                lines.append(f"{unk}  →  {site}" + (f"  ({c['place']})" if c["place"] else "")
                             + f"   camera {c['camera']}")
            else:
                lines.append(f"{unk}  →  no location fits")
        if res["unvisited"]:
            lines.append("No unknown placed at: " + ", ".join(res["unvisited"]) +
                         "  (no new card from there: not visited, or a card still to import)")
        ttk.Label(fit, text="\n".join(lines), style="CardTitle.TLabel", justify="left").pack(
            anchor="w", padx=8, pady=6)
        best = dict(res["best"])

        nb = ttk.Notebook(b)
        nb.pack(fill="both", expand=True, pady=(4, 0))
        for u in res["unknowns"]:
            f = ttk.Frame(nb, padding=8)
            nb.add(f, text=f"{u['camera']} → {best.get(u['camera']) or '?'}")
            self._unknown_tab(f, u, best.get(u["camera"]))
        ttk.Button(b, text="Close", command=self.destroy).pack(anchor="e", pady=(8, 0))

    def _photo(self, parent, title, path, when=None):
        cell = ttk.Frame(parent)
        ttk.Label(cell, text=title, style="CardTitle.TLabel").pack(anchor="w")
        ttk.Label(cell, text=f"{when:%Y-%m-%d %H:%M:%S}" if when is not None else " ",
                  style="Hint.TLabel").pack(anchor="w")
        lbl = ttk.Label(cell, cursor="hand2" if path else "")
        lbl.pack(anchor="w", pady=2)
        self._set_photo(lbl, path)
        return cell, lbl

    def _set_photo(self, lbl, path, when_lbl=None):
        lbl.unbind("<Button-1>")
        if not path:
            lbl.configure(image="", text="(no photo)", width=0)
            return
        try:
            from PIL import Image, ImageOps, ImageTk
            im = Image.open(path)
            im.draft("RGB", (self.tw * 2, self.th * 2))
            im = ImageOps.exif_transpose(im.convert("RGB"))
            im.thumbnail((self.tw, self.th))
            ph = ImageTk.PhotoImage(im)
            self._imgs.append(ph)
            lbl.configure(image=ph, text="")
            lbl.bind("<Button-1>", lambda e: open_file(path))
            tip(lbl, f"{path}\nClick to open full size.")
        except Exception as e:
            lbl.configure(image="", text=f"(can't show: {e})")

    def _unknown_tab(self, f, u, best_site):
        unk = u["camera"]
        ttk.Label(f, text=f"{unk}:  {u['photos']:,} photos,  {u['first']:%Y-%m-%d %H:%M} → "
                  f"{u['last']:%Y-%m-%d %H:%M}", style="CardWhen.TLabel").pack(anchor="w")

        photos = ttk.Frame(f)
        photos.pack(fill="x", pady=6)
        c1, _ = self._photo(photos, f"{unk}: first photo", u["first_path"], u["first"])
        c1.grid(row=0, column=0, sticky="nw", padx=(0, 10))
        tip(c1, "The new card's first photo. A hand or face on the lens means someone was "
                "setting the camera up: the card swap happened right then.")
        c2, _ = self._photo(photos, f"{unk}: daytime view", u["midday_path"], u["midday"])
        c2.grid(row=0, column=1, sticky="nw", padx=(0, 24))
        ttk.Separator(photos, orient="vertical").grid(row=0, column=2, sticky="ns", padx=4)
        cand = {}
        c3, l3 = self._photo(photos, "Old card's last photo", None)
        c3.grid(row=0, column=3, sticky="nw", padx=(16, 10))
        tip(c3, "The selected location's newest photo before the unknown started (often a "
                "person arriving to swap the card).")
        c4, l4 = self._photo(photos, "Closest-looking photo there", None)
        c4.grid(row=0, column=4, sticky="nw")
        tip(c4, "The photo from the selected location that looks most like the unknown's "
                "daytime view.")
        heads = [w for w in c3.winfo_children()] + [w for w in c4.winfo_children()]

        cols = [c[0] for c in CAND_COLS]
        tf = ttk.Frame(f)
        tf.pack(fill="x", pady=(4, 2))
        tree = ttk.Treeview(tf, columns=cols, show="headings", selectmode="browse",
                            height=max(2, min(6, len(u["candidates"]))))
        for key, heading, width, anchor in CAND_COLS:
            tree.heading(key, text=heading)
            tree.column(key, width=int(width * self.k), anchor=anchor,
                        stretch=key == "notes")
        tree.pack(fill="x")
        tip(tree, COL_HELP)
        for c in u["candidates"]:
            cand[c["site"]] = c
            tree.insert("", "end", iid=c["site"], values=[
                c["site"] + (f"  {c['place']}" if c["place"] else ""),
                c["camera"],
                f"{c['old_last']:%Y-%m-%d %H:%M}" if c["old_last"] is not None else "–",
                identify.gap_text(c["gap"]),
                "–" if c["scene"] is None else f"{c['scene']:.2f}",
                f"{c['score']:.2f}",
                "; ".join(c["notes"])], tags=("best",) if c["site"] == best_site else ())
        tree.tag_configure("best", font="HCBold")

        if u["ruled_out"]:
            ttk.Label(f, text="Ruled out:\n" + "\n".join(f"  {s}: {why}"
                                                        for s, why in u["ruled_out"]),
                      style="Hint.TLabel", justify="left").pack(anchor="w", pady=(4, 0))

        row = ttk.Frame(f)
        row.pack(fill="x", pady=(8, 0))
        assign = ttk.Button(row, style="Accent.TButton")
        assign.pack(side="left")
        tip(assign, f"Move all of {unk}'s photos into the selected camera (asks first). "
                    "Results and review decisions are kept; the unknown camera is removed.")
        ttk.Button(row, text="Show first photo in folder",
                   command=lambda: u["first_path"] and show_in_folder(u["first_path"])).pack(
            side="left", padx=8)

        def selected(_e=None):
            sel = tree.selection()
            c = cand.get(sel[0]) if sel else None
            heads[0].configure(text=f"{c['site']}: old card's last photo" if c else
                               "Old card's last photo")
            heads[1].configure(text=(f"{c['old_last']:%Y-%m-%d %H:%M:%S}"
                                     if c and c["old_last"] is not None else " "))
            heads[3].configure(text=f"{c['site']}: closest-looking photo" if c else
                               "Closest-looking photo there")
            self._set_photo(l3, c and c["old_last_path"])
            self._set_photo(l4, c and c["closest_path"])
            assign.configure(text=f"{unk} is {c['camera']}…" if c else "Select a location",
                             state="normal" if c else "disabled",
                             command=lambda: c and self._assign(unk, c["camera"]))

        tree.bind("<<TreeviewSelect>>", selected)
        first = best_site if best_site in cand else (u["candidates"][0]["site"]
                                                     if u["candidates"] else None)
        if first:
            tree.selection_set(first)
        selected()

    def _assign(self, unk, cam):
        if self.app.busy() and self.app.job_kind != "check":
            messagebox.showinfo("HorseCam", "Another job is still running.", parent=self)
            return
        self.destroy()
        self.app.show_camera(unk)
        self.app.cameras.merge_unknown(unk, cam)
