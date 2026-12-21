# Changelog

## 0.4.0 – compare with your own file
- **② Clean → Compare with your own file**: load coordinates you cleaned or smoothed elsewhere (.csv, Excel .xlsx, or any
  tracking format TrackKit reads) and see them against the original – grey = original, colour = your file – in the
  video and the plots, with how many positions differ, are filled or are empty, and ⇢ biggest difference.
- TrackKit checks the match first and says it in plain words: which points match (by name, also `m1_nose_x` ↔ `m1/nose`),
  how the frames line up (frame column or row by row) and whether the number of frames differs, and whether your
  coordinates are in the same units and place (e.g. cm instead of pixels, shifted frames).
- The file is remembered for the recording. Excel .xlsx files are read without any extra library.

## 0.3.0 – clearer, stable view, reliable start
- **① Check says what is wrong and what to do**: a verdict and plain-language findings (unsure points, points that are
  almost never found, missing positions, long gaps, jumps, shaky positions, odd body proportions, points outside the
  picture, identity swaps between animals, …). Each says why it matters, **▶ Show me** goes to an example frame and
  **＋** adds the fix to the recipe in one click (✓ when your recipe already has it).
- **② Clean – compare one step**: 👁 Compare on every step (on automatically when you add a step or change its
  settings) shows the data just before and just after that step, in the video and the plots, live while you change the
  settings. A bar says how many points the step removed, filled or moved (on average / at most), with
  ⇢ biggest change. Each step now also reports how far it moved points.
- **Always clear what you see**: a label on the video says Original / Cleaned / Both (or Before / After of a step),
  the plot legend follows it.
- **Stable viewer**: the zoom and position stay when you move through frames (the bar under the video no longer
  changes height, and a size change keeps your zoom instead of resetting it).
- **Start from the icon / the app's Start button works reliably**: on Windows every launcher now goes through
  `start.bat` (it checks Python and the libraries each time, runs in the background when all is ready and opens a
  window when something must be installed); on Mac the icon checks the Python too, and tells you – with the last lines
  of the log – if TrackKit could not start instead of doing nothing. When started without a window TrackKit writes
  to `~/.trackkit/trackkit.log` and opens the setup window itself if libraries are missing. Existing icons are
  updated automatically at the first start of this version.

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
