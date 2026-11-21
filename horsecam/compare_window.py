"""'Which camera took this card?' — card photos beside each candidate camera's
closest-looking photos, so a person can confirm the camera by eye."""
import os
import tkinter as tk
from tkinter import ttk

from . import scene
from .cameras_tab import open_file
from .tooltip import tip

INTRO = {
    "strong": "The photos clearly match the first camera below. Check that the card's "
              "photos (top row) show the same place, then press its Import button.",
    "possible": "The app isn't sure which camera took this card. Compare the card's photos "
                "(top row) with each camera's closest-looking photos and pick the camera "
                "showing the same place: look at fixed things like trees, posts, the "
                "skyline and the ground.",
    "none": "These photos don't look like any camera's usual view, so the closest ones "
            "below may all be wrong. If none shows the same place, choose the camera from "
            "'Another camera', or press 'Camera unknown'.",
}


class CompareWindow(tk.Toplevel):
    def __init__(self, app, found, card_last):
        super().__init__(app)
        self.app = app
        self.title("Which camera took this card?")
        self.transient(app)
        self._imgs = []                       # keep PhotoImage references alive
        ex = found["examples"]
        k = app._text_scale()
        cols = max(1, len(ex["card"]))
        rows = 1 + len(ex["cameras"])
        # photos as big as fit on screen beside the labels and under the text
        tw = int(min(300 * k, (self.winfo_screenwidth() - 260 * k) / cols - 16,
                     ((self.winfo_screenheight() - 330 * k) / rows - 10) * 16 / 9))
        th = tw * 9 // 16

        body = ttk.Frame(self, padding=10)
        body.pack(fill="both", expand=True)
        ttk.Label(body, text=INTRO[found["level"]], wraplength=tw * cols + 200 * k,
                  justify="left").grid(row=0, column=0, columnspan=cols + 2, sticky="w",
                                       pady=(0, 8))
        ttk.Label(body, text="This card", style="CardTitle.TLabel").grid(
            row=1, column=0, sticky="nw", padx=(0, 10))
        for j, p in enumerate(ex["card"]):
            self._thumb(body, p, tw, th).grid(row=1, column=1 + j, padx=4, pady=4)
        ttk.Separator(body).grid(row=2, column=0, columnspan=cols + 2, sticky="ew", pady=6)

        scores = dict(found["ranking"])
        for i, (cam, refs) in enumerate(ex["cameras"].items()):
            r = 3 + i
            target = scene.follow(cam, app.history, card_last)
            text = f"{cam}\nscore {scores[cam]:.2f}"
            if target != cam:
                text += f"\n→ {target}\n(replaced it before\nthese photos)"
            ttk.Label(body, text=text, style="CardWhen.TLabel" if i == 0 else "TLabel",
                      justify="left").grid(row=r, column=0, sticky="nw", padx=(0, 10), pady=4)
            for j, p in enumerate(refs):
                self._thumb(body, p, tw, th).grid(row=r, column=1 + j, padx=4, pady=4)
            b = ttk.Button(body, text=f"Import as {target}",
                           style="Accent.TButton" if i == 0 else "TButton",
                           command=lambda t=target: self._use(t))
            b.grid(row=r, column=1 + cols, sticky="w", padx=(8, 0))
            tip(b, f"These show the same place: copy the card's photos in as {target}, then "
                   "check them for horses, people and other animals. Only asks again if "
                   "something looks wrong.")

        r = 3 + len(ex["cameras"])
        if not ex["card"]:
            ttk.Label(body, text="(no photos on this card to show)", style="Hint.TLabel").grid(
                row=1, column=1, sticky="w")
        ttk.Separator(body).grid(row=r, column=0, columnspan=cols + 2, sticky="ew", pady=6)
        other = ttk.Frame(body)
        other.grid(row=r + 1, column=0, columnspan=cols + 2, sticky="w")
        ttk.Label(other, text="Another camera:").pack(side="left")
        self.other = tk.StringVar()
        ttk.Combobox(other, textvariable=self.other, values=app.camera_choices(),
                     state="readonly", width=24).pack(side="left", padx=8)
        b = ttk.Button(other, text="Import", command=self._other)
        b.pack(side="left")
        tip(b, "The right camera isn't shown above? Choose it from the list and import the "
               "card as that camera.")

        foot = ttk.Frame(body)
        foot.grid(row=r + 2, column=0, columnspan=cols + 2, sticky="ew", pady=(10, 0))
        b = ttk.Button(foot, text="Camera unknown", command=self._unknown)
        b.pack(side="left")
        tip(b, "Can't tell which camera this is? Import it as a new unknown camera "
               "(Unknown-1, Unknown-2, …). You can say which camera it was later on the "
               "Cameras tab ('Unknown camera is…').")
        ttk.Label(foot, text="Click a photo to see it full size.", style="Hint.TLabel").pack(
            side="left", padx=12)
        b = ttk.Button(foot, text="Not now", command=self._not_now)
        b.pack(side="right")
        tip(b, "Close without importing. Nothing is copied; the Import tab shows the card "
               "as not imported, with a button to come back here.")
        folders = list(dict.fromkeys(os.path.dirname(p) for p in ex["card"]))
        if folders:
            b = ttk.Button(foot, text="Open card folder", command=lambda: open_file(folders[0]))
            b.pack(side="right", padx=8)
            tip(b, f"Open the folder on the card holding these photos in File Explorer, to "
                   f"look through more of them.\n{folders[0]}")
        self.bind("<Escape>", lambda e: self._not_now())
        self.protocol("WM_DELETE_WINDOW", self._not_now)
        self.focus_set()

    def _import(self, cam):
        self.destroy()
        self.app.cam_var.set(cam)
        self.app.after(200, lambda: self.app._when_free(
            lambda: self.app.import_card(confirmed=True)))

    def _use(self, cam):
        self.app.card_match = cam             # confirmed by eye
        self.app.log(f"Card camera confirmed by eye: {cam}")
        self._import(cam)

    def _other(self):
        """A camera picked from the list; the import warns if the photos look like
        the app's strong match instead."""
        if self.other.get():
            self.app.log(f"Card camera chosen from the list: {self.other.get()}")
            self._import(self.other.get())

    def _unknown(self):
        self.destroy()
        self.app.after(200, lambda: self.app._when_free(self.app.import_unknown))

    def _not_now(self):
        """Closed without importing: the Import tab says the card is waiting."""
        self.destroy()
        self.app.show_waiting(True)

    def _thumb(self, parent, path, w, h):
        lbl = ttk.Label(parent, cursor="hand2")
        try:
            from PIL import Image, ImageOps, ImageTk
            with Image.open(path) as im:
                im.draft("RGB", (w * 2, h * 2))
                im = ImageOps.exif_transpose(im.convert("RGB"))
                im.thumbnail((w, h))
                ph = ImageTk.PhotoImage(im)
            self._imgs.append(ph)
            lbl.configure(image=ph)
        except Exception as e:                       # unreadable / missing file
            lbl.configure(text=f"(can't show photo:\n{e})", width=30)
        lbl.bind("<Button-1>", lambda e: open_file(path))
        tip(lbl, path)
        return lbl
