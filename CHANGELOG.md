# Changelog

## 0.2.1 – setup that checks itself
- `start.bat` (Windows) chooses a Python that all libraries support (3.13, 3.12, 3.14, 3.11, 3.10). If there is none –
  e.g. only Python 3.15, for which h5py can't be installed yet – it installs Python 3.13 next to it (Python install
  manager or winget) and sets TrackKit up again. `start.command` (Mac) also picks a suitable Python.
- An environment made with an unsuitable Python is made again automatically; libraries are installed as ready-made
  packages when possible (`--prefer-binary`).
- If an optional library (h5py, pynwb, ndx-pose) still fails, TrackKit installs the others and starts anyway: it says which
  files can't be opened, and .h5 / .nwb files are listed as skipped with the reason.

## 0.2.0 – more trackers, 3D, Kalman, zones, videos
- New formats: Anipose and DANNCE (3D), DeepLabCut 3D (z is now used), Facemap, MMPose, idtracker.ai, TRex, NWB (ndx-pose).
- 3D data: top and side views (x–y, x–z, y–z); checks, cleaning, hand corrections and variables use x, y and z.
- ② Clean: new **Kalman filter** step (constant-velocity Kalman filter + RTS smoother): smooths, fills short gaps,
  optionally replaces outliers; unsure points count less.
- ③ Variables: **zone analysis** (time inside, entries, first time inside / first entry, visit lengths, minimum visit)
  and a **heatmap** of any point.
- Display: **align to the animal** (the view turns so the animal faces up); ④ Save: **egocentric table**.
- ④ Save: **NWB** export, zones table, heatmap picture, **video with the points** drawn on it, and the **worst frames
  for DeepLabCut** (images + CollectedData csv in the labeled-data layout, with a README).
- Needs two new libraries (pynwb, ndx-pose): they are installed automatically at the next start.

## 0.1.0 – first version
- Open a folder (with subfolders) or one file: DeepLabCut (.csv / .h5, single and multi-animal), SLEAP (analysis .h5,
  .csv), Lightning Pose and other DLC-format files, YOLO pose label folders, any table with x / y columns.
  Each tracking file is matched with its video by name.
- Points drawn on the raw video (size, colours, names, skeleton, trails, brightness / contrast), play, step, zoom.
- ① Check: quality per body part, list of problems (unsure / missing stretches, jumps, odd skeleton lengths) on the timeline.
- Plots of x, y, likelihood, speed and variables – original vs cleaned, with removed / interpolated / corrected points.
- ② Clean: a recipe of steps (likelihood, outside the frame, jump filter, speed limit, skeleton check, interpolation,
  smoothing, identity swap), each reporting what it changed; suggested recipe; hand corrections.
- ③ Variables: speed, acceleration, distances, angles, joint angles, turning speed, centroids, distance travelled,
  zones, formulas; frame rate and scale (measured on the video).
- ④ Save: cleaned data in the same format, long table with point status, variables, report, recipe; the same recipe for
  all files of a folder. Work is saved automatically next to the data.
- Install as an app, start at login, automatic updates from GitHub.
