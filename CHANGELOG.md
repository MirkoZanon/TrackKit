# Changelog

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
