# TrackKit

<img src="static/icons/icon-512.png" width="96" align="right" alt="TrackKit icon">

**Look at, check, clean and analyse pose-tracking data** – from [DeepLabCut](https://github.com/DeepLabCut/DeepLabCut),
[SLEAP](https://sleap.ai), [Lightning Pose](https://github.com/paninski-lab/lightning-pose),
[YOLO pose](https://docs.ultralytics.com/tasks/pose/), [Anipose](https://anipose.readthedocs.io) and
[DANNCE](https://github.com/spoonsso/dannce) (3D), [Facemap](https://github.com/MouseLand/facemap),
[MMPose](https://github.com/open-mmlab/mmpose), [idtracker.ai](https://idtracker.ai), [TRex](https://trex.run),
[NWB](https://www.nwb.org) files (ndx-pose) or any table with x / y columns – **on top of the raw videos**.

It runs **on your own computer** (Mac, Windows or Linux). The browser is only its window: nothing is uploaded anywhere.
Your original files are **never modified**.

- **Smart import**: open a folder and TrackKit finds every tracking file in it and its subfolders, recognises the format,
  and matches each file with its video by name (`mouse1.mp4` ↔ `mouse1DLC_resnet50_….csv`). Single- and multi-animal.
- **Points drawn on the raw video** (not the trackers' labeled videos): change size, colours, names, skeleton, trails,
  brightness / contrast at any time. Play, step frame by frame, zoom. Works without a video too.
- **① Check**: TrackKit says **in plain words what is wrong** with the tracking (unsure or never-found points, gaps,
  jumps, shaky positions, odd body proportions, points outside the picture, identity swaps between animals), why it
  matters and what to do – **one click** shows an example frame or adds the fix to the recipe. Plus quality per body part
  and a list of every problem, marked on the timeline.
- **Plots** of x, y, likelihood, speed and your variables, original (grey) and cleaned side by side, with removed,
  interpolated and corrected points marked. Fast with hundreds of thousands of frames.
- **② Clean** with a recipe of steps you can see and change: likelihood filter, outside the frame, jump filter
  (running median), speed limit, skeleton check, interpolation (linear / pchip / cubic / nearest), smoothing
  (Savitzky–Golay / median / Gaussian / mean), a **Kalman filter + smoother**, identity swaps for several animals –
  each step says **how many points it removed, filled or moved and where**. **👁 Compare** shows the data just before
  and after one step, live while you change its settings. Or let TrackKit **suggest a recipe** from the check.
- **Compare with your own file**: load coordinates you cleaned elsewhere (.csv, Excel .xlsx, any tracking format) and see
  them against the original in the video and the plots – TrackKit first checks that points, frames and units match.
- **Correct by hand**: drag a point, delete it, restore it, place a missing one.
- **③ Variables**: speed, acceleration, distances, direction, joint angles, turning speed, body centre (new points),
  distance travelled, zones (drawn on the video) with **time inside, entries, latencies and visit lengths**, a **heatmap**,
  your own formulas – in px or cm (measure the scale on the video).
- **Align to the animal**: turn the view so the animal always faces up, and save **egocentric coordinates**.
- **3D data** (Anipose, DANNCE, DeepLabCut 3D): look from the top or the sides; cleaning and variables use x, y and z.
- **④ Save**: cleaned data in the **same format** (DeepLabCut .csv, SLEAP analysis .h5) or a long table with the status
  of every point, the variables, a **report** of everything that was done (for your methods section) and a **recipe**
  file, or **NWB** (ndx-pose). Apply the same recipe to **all files of a folder** in one click.
- **🎬 A video with the points** drawn on it, exactly as you see them, for any range of frames.
- **🏷 The worst frames for DeepLabCut**: the frames where the tracking was worst, as images with the points already placed
  (DeepLabCut `labeled-data` layout), to correct them and retrain the network.
- Your work is **saved automatically** next to the data and reloaded when you open the file again.

Built-in guide: **? Guide** in the app, or the **(i)** next to each setting.

---

## Contents
1. [Install](#1-install)
2. [Start and stop](#2-start-and-stop)
3. [How to use it](#3-how-to-use-it)
4. [Supported files](#4-supported-files)
5. [What the cleaning steps do](#5-what-the-cleaning-steps-do)
6. [Output files](#6-output-files)
7. [Troubleshooting](#7-troubleshooting)
8. [Updating](#8-updating)
9. [For developers](#9-for-developers)
10. [Publishing a new version (maintainers)](#10-publishing-a-new-version-maintainers)

---

## 1. Install

You need **Python 3.10 or newer**. Everything else is installed automatically the first time.

### Mac
1. **Python**: open the Terminal app and type `python3 --version`. If it says `Python 3.10` or higher you're done;
   otherwise install it from <https://www.python.org/downloads/>.
2. **Get TrackKit**: on GitHub click **Code → Download ZIP** and unzip it somewhere permanent
   (e.g. `Documents/TrackKit`), or clone it: `git clone https://github.com/MirkoZanon/TrackKit.git`.
3. **Double-click `start.command`.** The first time macOS may say it "can't be opened because it is from an
   unidentified developer": right-click the file → **Open** → **Open** (only needed once).
4. The first start takes a minute or two (it installs what it needs). Then TrackKit opens in its own window.

### Windows
1. **Python**: any Python 3.10 – 3.14 from <https://www.python.org/downloads/> (tick **"Add python.exe to PATH"**).
   If you have none – or only a newer one, such as 3.15, for which some libraries are not ready yet – `start.bat`
   installs Python 3.13 next to it by itself (with the Python install manager or winget); your Python stays.
2. **Get TrackKit** (Download ZIP, then right-click it → **Extract All…**, or `git clone`). Put it in a normal folder
   such as `C:\Users\<you>\TrackKit` – better not inside OneDrive.
3. **Double-click `start.bat`.** If SmartScreen warns you: *More info* → *Run anyway*.
4. The first start shows its progress (1–3 minutes). The libraries are installed in `%USERPROFILE%\.trackkit\venv`.

### Linux
`python3 -m venv .venv && .venv/bin/pip install -r requirements.txt && .venv/bin/python app.py`

## 2. Start and stop

- **Install as an app (recommended)**: after the first start, open **⚙ Settings** → **Install TrackKit as an app**
  (Chrome, Edge or Brave). TrackKit then has its own icon in the Dock / taskbar and its own window.
  If TrackKit isn't running when you open the app, the app shows a **Start TrackKit** button.
- **Start in the background when I log in** (Settings): the app then opens instantly.
- No Chromium browser? Settings → *Create a simple start icon instead*.
- Or simply double-click `start.command` (Mac) / `start.bat` (Windows) – the Terminal window can be minimised; closing it stops TrackKit.
- **Stop**: *Quit TrackKit* at the bottom of the Home page.

## 3. How to use it

1. **Open a folder** (or one file). The list shows every tracking file with its format, frames, points and video.
   Click one to open it; switch between files with the selector at the top.
2. **① Check** – how good is the tracking? Set the likelihood threshold; look at the table and at the problems
   (red on the timeline; click one, or press `[` `]`). Points are drawn on the video: hollow = unsure.
3. **② Clean** – press **✨ Suggest a cleaning recipe** (in ① Check) or add steps yourself. Every change updates the video,
   the plots and the counts at once. Compare **Cleaned / Original / Both** above the video, or what one step does with its
   **👁 Compare** button (grey = before the step, colour = after it). The label on the video always says what you see.
   Turn on **✎ Correct** (or press `E`) to fix single frames by hand.
4. **③ Variables** – set the frame rate and the scale (📏 measure on the video), then add what you need.
5. **④ Save** – save this file, or apply the same recipe to the other files of the folder and save them all.

Keys: `Space` play/pause · `←` `→` frame (`Shift`: 10) · `[` `]` previous/next problem · `↑` `↓` select point ·
`E` correct · `Delete` / `R` remove / restore (correcting) · `H` guide.

## 4. Supported files

| Tool | Open | Notes |
|---|---|---|
| DeepLabCut | `…DLC_….csv` or `.h5` (single / multi-animal, `_filtered`, `_el`) | If both exist, the .csv is used. The skeleton is read from `config.yaml` in a folder above, if present. |
| SLEAP | analysis `.h5` (*File → Export Analysis HDF5*) or the `.csv` export | `.slp` project files must be exported first |
| Lightning Pose and other tools writing the DLC format | `.csv` | read like DeepLabCut |
| YOLO pose (Ultralytics) | the `labels/` folder of `predict(save_txt=True)` | relative coordinates: the video is needed for pixels; no identities across frames |
| Anipose (3D) | `pose-3d/*.csv` (`<part>_x/_y/_z/_score…`) | shown in space (top / side views); score = likelihood |
| DANNCE (3D) | `save_data_AVG.mat` (`pred`, `p_max`) | joint names from a skeleton `.mat` (`joint_names`, `joints_idx`) next to it |
| DeepLabCut 3D | triangulated `.csv` / `.h5` with x, y, z | |
| Facemap | `<video>_FacemapPose.h5` | |
| MMPose | the `.json` of the inferencer (`pred_out_dir`) | no identities across frames |
| idtracker.ai | `session_<video>/trajectories/trajectories.h5` (or `.npy`, `trajectories.csv`, tidy csv) | one point per animal; likelihood = identity probability |
| TRex | the exported `<video>_fish0.npz`, `_fish1.npz` … (or .csv) | head + centre per animal, cm → px with `cm_per_pixel` |
| NWB | `.nwb` with ndx-pose `PoseEstimation` | one animal per PoseEstimation |
| Any table | `.csv` with `<part>_x`, `<part>_y` (+ `_likelihood` / `_score` / `_p`, optional `_z`) columns, optional `frame` | |

Videos are read with OpenCV (mp4, avi, mov, mkv, …), frame-exact.

## 5. What the cleaning steps do

All steps work on a **copy**, in the order of the recipe; each point keeps a status
(original / removed / interpolated / smoothed / manual).

| Step | What it does to the data |
|---|---|
| Likelihood filter | points with likelihood below the threshold lose their position |
| Outside the frame | points outside the video (or a box) lose their position |
| Jump filter | points farther than *max distance* from the running median of their own trajectory are removed |
| Speed limit | points farther than *max speed × frames* from the last good position are removed |
| Skeleton check | when a skeleton segment's length is abnormal (median ± k·MAD), the less sure of its two points is removed |
| Interpolation | gaps up to *n* frames with a valid point on both sides are filled (linear / pchip / cubic / nearest) |
| Smoothing | each continuous stretch is filtered (Savitzky–Golay / median / Gaussian / mean); gaps are never bridged |
| Kalman filter | constant-velocity Kalman filter + RTS smoother per coordinate: smooths, fills gaps up to *n* frames, optionally replaces outliers; unsure points count less |
| Swap identities | two animals' points are exchanged in a range of frames |
| Hand corrections | applied last: moved / removed / restored points |

The report saved with the data describes every step with its settings and how many points it changed.

## 6. Output files

Everything goes to a folder `trackkit/` **next to the tracking file**:

| File | Content |
|---|---|
| `<name>_clean.csv` / `<name>_clean.analysis.h5` / `<name>_clean.nwb` | cleaned data, same format as the original (DeepLabCut .csv; SLEAP .h5 for SLEAP; same table for tables and Anipose) or NWB |
| `<name>_clean_long.csv` | (option) one row per frame and point: frame, time, individual, body part, x, y, likelihood, status |
| `<name>_variables.csv` | your variables, with frame and time |
| `<name>_report.md` | what was done, in which order, with which settings and how many points changed |
| `<name>_recipe.json` | the recipe, skeleton, units and variables – load it on other files |
| `<name>_zones.csv` | per zone: time inside, share, entries, first time inside / first entry, mean and longest visit |
| `<name>_heatmap.png` | where a point spent its time, over the video's background |
| `<name>_egocentric.csv` | (option) every point in the animal's own coordinates (forward, left) |
| `<name>_labeled_clean_<from>-<to>.mp4` | (🎬) the video with the points drawn on it |
| `for_deeplabcut/labeled-data/<video>/` | (🏷) worst frames as PNG + `CollectedData_<scorer>.csv` + README with the next steps |
| `<name>.trackkit.json` | your work in progress (saved automatically) |

Likelihood in the cleaned file: by default removed points get 0 and interpolated / corrected points get 1, so tools that
filter by likelihood (SimBA, DLC tools…) treat them correctly. Choose *keep the original values* to change this.

## 7. Troubleshooting

- **"Failed building wheel for h5py" / "could not find module hdf5.dll"** – your Python is too new for h5py. Start
  version 0.2.1 or later with `start.bat` / `start.command` again: it picks (or installs) Python 3.13 and sets TrackKit up
  again. If h5py still can't be installed, TrackKit starts anyway and says which files can't be opened.
- **The icon / the app's Start button does nothing** – start once with `start.command` / `start.bat` (it installs
  what is missing); from 0.3.0 on the icons do this themselves and open a window when something must be installed.
  On Mac a message shows the last lines of the log; everything is also in `~/.trackkit/trackkit.log`.
- **The first start fails** – usually no internet or a proxy: start again. Delete the `.venv` folder (Mac) or
  `%USERPROFILE%\.trackkit\venv` (Windows) to install from scratch.
- **No tracking files found** – see *4. Supported files*; `.slp` files must be exported from SLEAP first.
- **No video found** – the file name of the tracking data must start with the video's name. Otherwise choose it with
  *Choose the video…* (it is remembered).
- **Points are shifted** – the tracking was done on a cropped / resized copy of the video: open it with that copy.
- **Playing is jerky** – Settings → *Video frames* → a smaller width.
- **"Port 5057 is used by another program"** – start with `python app.py --port 5058`.

## 8. Updating

TrackKit updates itself from this GitHub page:
- When a new version exists, a yellow **⬆ Update** button appears at the top: **Install update** → **Restart**.
  Your settings and your work are kept; a backup of the old version goes to `~/.trackkit/backups`.
- By default new versions are installed **automatically when TrackKit starts** (Settings → Updates).
- If your TrackKit folder is a `git clone`, updating runs `git pull` (the start file does this too).

## 9. For developers

```
app.py         Flask server: API, sessions (one per open file), export, batch, settings, updates (port 5057)
trackio.py     reading / writing all formats (DeepLabCut, SLEAP, YOLO, Anipose, DANNCE, Facemap, MMPose, idtracker.ai,
               TRex, NWB, tables); finding files + videos in a folder
exports.py     video with the points, heatmap picture, frames for DeepLabCut
processing.py  the check (quality, problems), the cleaning steps (incl. Kalman), variables (incl. a safe formula evaluator),
               zone statistics, egocentric coordinates, choice of the worst frames
video.py       exact frames of the raw videos as JPEG (OpenCV), with a small cache
updater.py     checks GitHub for new versions and installs them (update.json = which repository)
launcher.py    opens the app window (Chrome/Edge/Brave --app), app icon, start at login
static/        the interface: index.html, app.css, app.js, help.js (texts of the Guide and (i) buttons)
```

Run without the start files: `python -m venv .venv && .venv/bin/pip install -r requirements.txt && .venv/bin/python app.py`
(`--port N`, `--no-browser`).

The engine can be used from Python too:

```python
import trackio, processing as pr
ds = trackio.read("mouse1DLC_resnet50_xyzshuffle1_100000.csv")
steps = [{"type": "likelihood", "params": {"threshold": 0.9}},
         {"type": "jumps", "params": {"max_dist": 20, "window": 7}},
         {"type": "interpolate", "params": {"method": "pchip", "max_gap": 10}},
         {"type": "smooth", "params": {"method": "savgol", "window": 7, "order": 2}}]
out = pr.run_pipeline({"x": ds.x, "y": ds.y, "p": ds.p}, steps, [], {"tracks": ds.tracks})
print([r["text"] + f": {r['changed']}" for r in out["reports"]])
```

## 10. Publishing a new version (maintainers)

1. Make the changes, raise the number in `VERSION` (e.g. `0.1.0` → `0.2.0`) and add a `## 0.2.0` section
   at the top of `CHANGELOG.md` (it becomes the "What's new" text shown in the app).
2. `git add -A && git commit -m "TrackKit 0.2.0" && git push`
3. The GitHub Action in `.github/workflows/release.yml` creates the release `v0.2.0` with a zip by itself.
   Every installed TrackKit then shows the Update button.

## Licence
[MIT](LICENSE). Third-party libraries (installed from PyPI, not included here): see [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
TrackKit only reads and writes the file formats of DeepLabCut, SLEAP, Ultralytics, Anipose, DANNCE, Facemap, MMPose,
idtracker.ai and TRex; it contains none of their code. NWB files are written with pynwb and ndx-pose.
