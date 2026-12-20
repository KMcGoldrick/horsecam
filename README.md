# HorseCam

Windows app for the trail-cam horse study: copy photos off the SD cards,
find the photos with horses, sort them into folders, and plot when horses show up.

## Install (once)

1. Install **Python 3.12** from python.org — tick **"Add python.exe to PATH"**.
2. Unzip this folder somewhere permanent (e.g. `C:\HorseCam`).
3. Double-click **setup.bat**. Answer **Y** if the PC has an NVIDIA graphics card.
4. Double-click **HorseCam.bat** to start the app.
5. On the **Import photos** tab press **Choose study folder…** and pick the folder
   that holds one folder per camera. The folder names become the camera names.

The first detection run downloads the model (~40 MB), so be online for that.

## First pass: photos you already copied

Your existing layout works as-is:

```
D:\HorseStudy\              <- choose this folder
  North Gate\DCIM\...
  Creek\DCIM\...
```

After choosing the folder, press **Index, then find horses**. Indexing reads each
photo once to record its date and a fingerprint (hash); nothing is copied or moved.
If the same card was copied twice, the second copy is detected and skipped.

## Every card swap (~2 months)

1. **Insert the card.** HorseCam notices it and scans it: photo count, dates, whether
   it was already imported, and which camera took it (by comparing the view with each
   camera's earlier photos).
2. **Confirm the camera by eye** — the one thing you do, all in one window. It shows the
   card's photos beside each likely camera's photos (the app's best guess first):
   - *Import as <camera>* on the row showing the same place;
   - *Another camera* — pick any camera from the list and *Import*;
   - *Camera unknown* — see below;
   - *Not now* (or close the window) — nothing is copied; the Import tab says the card
     is **not imported yet** with a *Choose camera and import…* button to come back.

   It only asks again if something looks wrong (photos that look like a different
   camera, dates that don't fit, or a card already imported).
   **Don't know the camera?** Press *Camera unknown*: the card becomes a new camera
   `Unknown-1` (then `Unknown-2`, …), checked and charted like any other. When you find
   out which camera it was, select it on the Cameras tab and press *Unknown camera is…*:
   its photos move into that camera (renamed, results and review decisions kept) and
   the unknown camera disappears.
   Not sure which it was? *Find unknown locations…* on the Cameras tab lists, for each
   unknown camera, the locations it could have been at: locations whose camera was taking
   its own photos at the same time are ruled out, the new card's first photo (a hand on the
   lens) is matched to the old card's last photo at each location, and the views are
   compared side by side. It suggests the best overall fit and which location got no new
   card (not visited); you confirm each one by eye.
3. **Everything else is automatic.** Photos are copied to `<camera>\photos\<YYYY-MM>\`
   and verified, then checked for horses, people and other animals. The *Progress*
   box on the Import tab says when the **card is safe to format** (right after the
   copy — no need to wait for the checking). Checking carries on by itself, even if
   the app is closed and reopened; *Stop* pauses it.
   Files already in the library are skipped, so importing the same card twice is
   harmless. Nothing on the card is changed. (Photos copied into a camera folder by
   hand: press *Index photos*.)
4. **Review** — in each camera folder, open `review\`. Uncertain photos have the
   candidate outlined in yellow. Move each into `review\yes` or `review\no`. If
   something in `horses\` isn't a horse, move it to `horses\_not_horse`.
   Press **Apply my review** on the Cameras tab.
   Your decisions override the model everywhere. People and other animals are copied
   to `<camera>\people\` and `<camera>\other_animals\<kind>\`.
5. **Histograms** — pick a chart, date range and cameras. *Save report* writes every
   chart as PNG plus CSVs (each horse photo, each visit, hourly counts, per-camera
   summary) into `reports\<date>\`.

## Cameras tab

One row per camera: photos, date range, days with photos (gaps = camera down),
photos checked / waiting, horse photos and %, horse days, visits, visits per day,
average and longest visit, busiest hour, photos still to review, and the first and
last horse photo. Click a camera to see its **first and last horse photo** with
date and time, with buttons to open the photo or show it in File Explorer.
It uses the horse threshold, visit gap and dates shared with the Histograms tab.
*Save table (CSV)* writes `reports\camera_stats_<date>.csv`.

## Reports tab

*Create Word report* writes `reports\HorseCam_report_<date>.docx` and opens it (6 pages). Page 1 has
the camera map (dots sized by photos with horses, labelled by location) and one table,
a row per location (a camera and its replacement count as one location):

| Location | Uploads | First date | Last date | Photos | % with horses | Photos with horses |

with a total row. A replaced camera is a footnote on its location ("Camera replaced
2026-10-15"); no serial numbers.

Then one chart per page (5 pages): horses by hour of day, hour of day at each location,
horses per day, location × hour of day, and horses by day of week. They count photos with
horses, grouped by location like the table, in the same colours as the map.

Before making the report it checks that nothing is pending: photos still being checked, uncertain photos not reviewed, photos sorted in the review folders but not applied (or sorted as both yes and no), unknown cameras, a scanned card not imported, cameras without a map location, or a job still running. A card import or camera move must finish first; for anything else you can make the report anyway, and a note at its top says how many photos weren't fully processed. The Reports tab shows the same one-line count; hover over it for the details.

An upload is one card import, or photos indexed in place, for one camera. *Uploads
from / To* limit the report to uploads made on those days (*Latest uploads only* fills
in the last upload day). The horse threshold and visit gap come from the Histograms tab.

## Study folder layout

```
<study folder>\
  horsecam.db              catalog of every photo and detection (keep this!)
  reports\                 saved charts and CSVs
  logs\                    one CSV per import / index run
  North Gate\
    DCIM\...               your own copies (indexed in place, never changed)
    photos\2026-12\        cards imported by the app
    horses\                photos with horses (copies)
    horses\_not_horse\     your false-positive corrections
    review\                uncertain photos with yellow boxes
    review\yes  review\no  your review decisions
  Creek\
    ...
```

The copies in `horses` and `review` are named
`<camera>_<date>_<time>_<source folder>_<file>` so they sort by time and never
collide (trail cams reuse IMG_0001 in every folder).

Don't rename a camera folder after indexing: the catalog stores paths, so a
renamed folder would be indexed again as a new camera.

## Visits vs photos

Trail cams shoot bursts — one horse grazing for 20 minutes can be 100 photos.
**Visits** groups a camera's horse photos into one event when they are less than
the *visit gap* (default 10 min) apart, timed by the first photo. Use visits for
attendance; photos is closer to time-in-view.

## Settings worth knowing

| Setting | Default | Notes |
|---|---|---|
| Model | yolo11m | `yolo11s` ≈ 2–3× faster, a little less accurate; `yolo11l` if you have a GPU |
| Image size | 960 | 1280 helps with horses far from the camera, but is slower |
| Horse threshold | 0.40 | Can be changed on the Histograms tab without re-running detection |
| Review threshold | 0.15 | Lower = more photos to review, fewer missed horses |

**Speed:** on a typical laptop CPU expect roughly 2–5 photos/second with
`yolo11m`; an NVIDIA GPU is 10–30× faster. A big batch can run overnight;
press Stop any time and resume later.

## Tips for clean data

- **Camera clocks.** The charts use each camera's clock. Set all six to the same
  time when you redeploy, and note that trail cams don't change for daylight
  saving (it ends **Nov 1, 2026**) — either keep cameras on standard time all
  year or reset them at each swap.
- **Night (IR) photos** are harder for the model. Check the review folder for
  dawn/dusk/night hours before trusting a low count at night.
- **Camera downtime.** `camera_summary.csv` shows how many days each camera
  produced any photo — a camera with a dead battery shows as a gap, not as
  "no horses". If your cameras support a time-lapse photo (e.g. one per hour),
  turning it on gives you a definite uptime record.
- **TRANSMIT folders are skipped.** Cellular cameras keep small copies of photos in a
  `TRANSMIT` folder on the card for sending; they duplicate the photos in `DCIM`, so
  imports ignore them. (1,780 such copies imported on 2026-11-21 were taken out of the
  catalog on 2026-12-19; the files are in `_removed_transmit_copies`, logged in
  `logs\remove_transmit_*.csv`.)
- Back up the whole study folder (including `horsecam.db`) to a second drive.
