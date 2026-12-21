/* TrackKit – the guide (Help window) and the small "i" explanations. */
"use strict";

const TIPS = {
  ego: "Turns the picture around the <b>centre</b> point so that the line centre → <b>facing</b> point always points up: you see every body part relative to the animal itself (e.g. centre = body centre, facing = nose). In ④ Save, the <b>egocentric table</b> gives every point in these coordinates: <i>forward</i> along the body, <i>left</i> to the animal's left, in pixels.",
  zones: "Computed from the zone variables of ③ (one row per zone). <b>Entries</b>: times the point came in from outside. <b>First in</b>: when it was inside the first time (0 if it starts inside); <b>1st entry</b>: the first entry from outside. A visit must last at least the frames you set, and shorter absences don't end it – so a point on the border isn't counted as many entries. Frames without position are not counted.",
  heatmap: "Where a point spent its time: the picture is divided into squares and each square is coloured by the share of frames the point was in it (smoothed by the value you set, in squares). Drawn on the median picture of the video, with your zones. Saved as …_heatmap.png in ④ Save.",
  render: "A new .mp4 of the frames you choose with the points drawn on the raw video – the way they look now (colours, size, trail, names, skeleton, hidden points, zones, dimming). Interpolated points get an orange ring, corrected ones a purple ring. Saved in the trackkit folder; the original video is not changed.",
  dlcframes: "Picks the frames where the tracker did worst (most unsure, missing or jumping points), spread over the recording, and saves them as images with a <code>CollectedData_&lt;scorer&gt;.csv</code> in DeepLabCut's <code>labeled-data</code> layout, with the points already placed (cleaned or original) so you only correct them. A README explains how to add them to your DeepLabCut project and retrain.",
  knoise: "How much the tracker's points wobble around the true position (standard deviation, pixels). Larger = smoother result, follows the measurements less. Typical: 1–5 px.",
  kaccel: "How freely the animal can change speed from one frame to the next (pixels per frame², standard deviation). Larger = follows fast movements better but smooths less. Typical: 0.5–3.",
  thr: "The <b>likelihood</b> (DeepLabCut) or <b>score</b> (SLEAP) is how sure the tracker was about each point, 0–1. Points below this value count as <b>unsure</b> in the check, are drawn hollow in <i>Original</i> view, and are the default threshold of the Likelihood filter. 0.6 is a common choice; DeepLabCut's own default is 0.6, many labs use 0.9.",
  jump: "A <b>jump</b> is a move between two frames that is much bigger than usual. Empty = automatic, separately for every point: its typical move per frame + 12 × its robust spread (MAD), at least 5 px. Type a number to use the same limit (pixels per frame) for all points.",
  score: "A rough summary: 100 minus the share of missing and unsure points, minus a penalty for jumps. Useful to compare files and to see what cleaning did – not a scientific measure.",
  reference: "Load coordinates you cleaned, smoothed or corrected in another program – a .csv or Excel .xlsx table (columns like <code>nose_x, nose_y</code>, optionally a <code>frame</code> column), or any tracking format TrackKit reads (e.g. a DeepLabCut file). TrackKit matches the points by name (ignoring case, spaces, _ and -; <code>m1_nose_x</code> matches <code>m1/nose</code>), the frames by frame number or row by row, and checks that the coordinates are in the same units and place. <b>👁 Show</b> then draws the original in grey and your file in colour, in the video and the plots, with how many positions differ. The file is remembered for this recording. Old .xls files: save them as .xlsx or .csv first.",
  recipe: "Steps run from top to bottom on a <b>copy</b> of the data; the original file is never changed. Change a value and the result updates at once – in the video, the plots and under each step. The recipe is saved automatically (in the <b>trackkit</b> folder next to the data) and is reloaded when you open the file again.",
  jumpdist: "How far (pixels) a point may be from the running median of its own trajectory. A median ignores single wrong frames, so a point that suddenly jumps away and back is far from it. Tip: about 3–5 × the usual frame-to-frame move (see the 95% value in the check).",
  calib: "<b>Frame rate</b> turns frames into seconds (speeds per second). It comes from the video; type a value if there is no video or it is wrong.<br><b>Scale</b> turns pixels into cm: how many pixels are 1 cm. Measure it on the video with 📏. Without a scale, distances stay in pixels.",
  skeleton: "Lines between body parts. Used for drawing and by the <b>Skeleton check</b> (which removes points that make a segment much longer or shorter than usual). DeepLabCut's skeleton is read from <code>config.yaml</code> if it is in a folder above the data; SLEAP files contain theirs.",
  elike: "<b>removed → 0, filled → 1</b>: points removed by cleaning get likelihood 0, interpolated and hand-corrected points get 1, all others keep the tracker's value. Programs that filter by likelihood (e.g. SimBA, DeepLabCut's own tools) then skip the removed points and use the filled ones.<br><b>keep</b>: the tracker's values everywhere (filled points keep the low likelihood they had).",
  batch: "Use this when you have checked one recording carefully and want the same treatment for all the others. Each file gets the steps, skeleton, units and variables of this one, is cleaned and saved, each with its own report. Look at a few of them afterwards (they also get a ✓ in the list).",
  virtual: "Points you created in ③ Variables (e.g. the centre of the body). They are computed from the cleaned points and can be used in other variables.",
  formula: "Use the names listed (point coordinates like <code>nose_x</code>, earlier variables by their name with _ instead of spaces, <code>frame</code>, <code>t</code> in seconds) and + − × / ** ( ), comparisons (&lt; &gt;) and functions: abs, sqrt, sin, cos, arctan2, degrees, radians, log, exp, minimum, maximum, where, clip, hypot, diff, gradient, smooth(x, w), unwrap, mean, median, std.<br>Example: <code>where(speed_centre &gt; 2, 1, 0)</code> = moving or not.",
};

const STEP_DETAIL = (title, what, how, params, tips) => `
  <p>${what}</p><h4>How the data is changed</h4><p>${how}</p>
  ${params ? `<h4>Settings</h4><ul>${params.map(([k, v]) => `<li><b>${k}</b>: ${v}</li>`).join("")}</ul>` : ""}
  ${tips ? `<div class="eg">${tips}</div>` : ""}`;

const HELP = [
  { id: "start", title: "Getting started", html: `
    <p>TrackKit shows the points found by a pose tracker (DeepLabCut, SLEAP, YOLO pose…) on top of the <b>raw video</b>, so you can
      see where the tracking is good and where it is not, clean it, compute new measures (speed, angles…) and save the result.</p>
    <ol>
      <li><b>Open a folder</b> (or one file). TrackKit searches it and its subfolders for tracking files and matches each one with its
        video by name. Click a row to open it.</li>
      <li><b>① Check</b>: TrackKit says in plain words what is wrong with the tracking, why it matters and what to do – <b>▶ Show me</b>
        goes to an example, <b>＋</b> adds the fix to the recipe. Below: a quality table per body part and every single problem (red on the
        timeline). <kbd>[</kbd> <kbd>]</kbd> jump to the previous / next problem.</li>
      <li><b>② Clean</b>: build a recipe of steps (or let TrackKit suggest one). Each step says how many points it removed, filled or moved.
        <b>👁 Compare</b> shows the data just before and just after one step – change its settings and watch it change.
        Fix single frames by hand with <b>✎ Correct</b>.</li>
      <li><b>③ Variables</b>: speed, distances, angles, body centre, zones, formulas.</li>
      <li><b>④ Save</b>: cleaned data (same format as the original), the variables, and a report that lists every change.
        The same recipe can be applied to all other files of the folder.</li>
    </ol>
    <p><b>What am I looking at?</b> The label at the top left of the video always says it: <i>Original</i> (as in the file), <i>Cleaned</i>
      (after your recipe) or <i>Both</i> (grey ring = original, coloured dot = cleaned). While you compare a step, these become
      <i>Before</i> / <i>After</i> / <i>Before + after</i> of that step, and a bar under the video says what the step changed.
      The zoom stays where you put it when you move through the frames; double-click or ⤢ to see the whole picture again.</p>
    <p>Your original files are <b>never changed</b>. Everything TrackKit writes goes to a folder called <code>trackkit</code> next to
      the data: your work (recipe, corrections, settings – saved automatically, reloaded next time) and what you save.</p>
    <h4>Keys</h4>
    <table><tr><td><kbd>Space</kbd></td><td>play / pause</td></tr><tr><td><kbd>←</kbd> <kbd>→</kbd></td><td>one frame (with <kbd>Shift</kbd>: 10)</td></tr>
      <tr><td><kbd>[</kbd> <kbd>]</kbd></td><td>previous / next problem</td></tr><tr><td><kbd>↑</kbd> <kbd>↓</kbd></td><td>select the previous / next point</td></tr>
      <tr><td><kbd>E</kbd></td><td>correct points on / off</td></tr><tr><td><kbd>Delete</kbd> / <kbd>R</kbd></td><td>(correcting) remove / restore the selected point in this frame</td></tr>
      <tr><td><kbd>Home</kbd> <kbd>End</kbd></td><td>first / last frame</td></tr><tr><td><kbd>H</kbd></td><td>this guide</td></tr></table>` },

  { id: "formats", title: "Files and formats", html: `
    <table>
      <tr><th>Tracker</th><th>What to open</th><th>Notes</th></tr>
      <tr><td>DeepLabCut</td><td><code>videoDLC_….csv</code> or <code>.h5</code> (also <code>_filtered</code>, multi-animal <code>_el</code> / <code>_bx</code>)</td><td>When both .csv and .h5 exist, the .csv is used (same data). The skeleton comes from <code>config.yaml</code> if it is in a folder above.</td></tr>
      <tr><td>SLEAP</td><td>analysis <code>.h5</code> – in SLEAP: <i>File → Export Analysis HDF5</i>; or the .csv export</td><td>.slp project files can't be read directly: export them first.</td></tr>
      <tr><td>Lightning Pose, DeepPoseKit, others</td><td>files in DeepLabCut format (scorer / bodyparts / coords header)</td><td>read like DeepLabCut</td></tr>
      <tr><td>YOLO pose (Ultralytics)</td><td>the <code>labels</code> folder of <code>predict(save_txt=True)</code>: one <code>video_N.txt</code> per frame</td><td>Coordinates are relative: the video is needed to get pixels. No identities between frames.</td></tr>
      <tr><td>3D: Anipose, DANNCE, DeepLabCut 3D</td><td>Anipose <code>pose-3d/*.csv</code>; DANNCE <code>save_data_AVG.mat</code> (joint names from a skeleton <code>.mat</code> with <code>joint_names</code> next to it); DeepLabCut 3D .csv/.h5 with x, y, z</td><td>Shown in space without video: choose the view above the picture (top x–y, side x–z or y–z). Cleaning, checks and variables use all three coordinates; directions (angle) are in the x–y plane.</td></tr>
      <tr><td>Facemap</td><td><code>video_FacemapPose.h5</code></td><td>Keypoints with likelihood.</td></tr>
      <tr><td>MMPose</td><td>the <code>.json</code> written by the inferencer with <code>pred_out_dir</code></td><td>No identities between frames: instances are ordered by confidence.</td></tr>
      <tr><td>idtracker.ai</td><td><code>session_&lt;video&gt;/trajectories/trajectories.h5</code> (or .npy, or <code>trajectories.csv</code>)</td><td>One point per animal; likelihood = identity probability. The video is found by the session folder's name.</td></tr>
      <tr><td>TRex</td><td>the exported <code>&lt;video&gt;_fish0.npz, _fish1.npz…</code> (or .csv)</td><td>Head and centre of each animal; converted from cm to pixels with cm_per_pixel when the files have it.</td></tr>
      <tr><td>NWB</td><td><code>.nwb</code> with ndx-pose PoseEstimation</td><td>Each PoseEstimation is one animal. ④ Save can also write NWB.</td></tr>
      <tr><td>Anything else</td><td>.csv with columns like <code>nose_x, nose_y, nose_likelihood</code> (also <code>.x/.y</code>, <code>score</code>, <code>conf</code>, <code>p</code>)</td><td>An optional column <code>frame</code> gives the frame numbers.</td></tr>
    </table>
    <h4>Matching data and videos</h4>
    <p>A tracking file belongs to the video whose name it starts with (<code>mouse1.mp4</code> ↔ <code>mouse1DLC_resnet50_….csv</code>,
      <code>mouse1.predictions.analysis.h5</code>). If no video is found, the points are shown on their own; choose the video with
      <i>Choose the video…</i>. TrackKit always uses the <b>raw video</b> and draws the points itself, so you can change how they look
      (the “labeled videos” made by the trackers can't be changed).</p>
    <h4>Big files</h4>
    <p>Hundreds of thousands of frames are fine: the plots draw the min–max of the frames under each pixel, the video frames are
      sent small (Settings → Video frames) and kept in memory once seen.</p>` },

  { id: "view", title: "Video, points and plots", html: `
    <ul>
      <li><b>Cleaned / Original / Both</b> (above the video): what is drawn. In <i>Both</i>, the original position is a grey ring,
        joined to the cleaned point by a dotted line when they differ.</li>
      <li>Symbols: ● point · ○ hollow = unsure (below the likelihood threshold, Original view) · ✕ red = removed by cleaning ·
        dashed orange ring = interpolated · ■ square = corrected by hand · ◆ = a new point (centroid).</li>
      <li>Click a point (or its name on the left) to <b>select</b> it: the plots show it. The tick box hides / shows it.</li>
      <li>Wheel = zoom, drag = move, double-click = fit.</li>
      <li><b>Timeline</b> (under the buttons): top = problems in the original data (darker = more points affected);
        bottom = what cleaning did to the selected point (red removed, orange filled, grey still missing, purple corrected).</li>
      <li><b>Plots</b>: grey = original, coloured = cleaned; red dots = removed, orange = interpolated, purple = corrected.
        Wheel zooms in time, drag moves, click goes to that frame. Tick <i>speed</i> to see jumps as spikes. Variables appear here when
        you tick <i>plot</i>.</li>
    </ul>` },

  { id: "check", title: "① The check", html: `
    <p>For every point (body part × animal):</p>
    <ul><li><b>mean p</b>: average likelihood. <b>unsure</b>: share of frames below the threshold. <b>missing</b>: frames without position.</li>
      <li><b>jumps</b>: frames where the point moved more than the jump limit since the previous frame.</li>
      <li><b>longest gap</b>: the longest stretch of missing or unsure frames – a hint for how far interpolation should go.</li></ul>
    <p>The <b>problems</b> list collects: stretches of ≥ 3 unsure / missing frames, single jumps, and frames where a skeleton segment has an odd
      length (more than 6 × its robust spread from its median, at least 10 px). Switch to <i>cleaned data</i> to see what is left after cleaning.</p>
    <p><b>✨ Suggest a cleaning recipe</b> builds: likelihood filter (your threshold) → outside the frame (if there is a video) → jump filter
      (4 × the typical 95% move) → interpolation of gaps up to ⅓ s → light Savitzky–Golay smoothing. It is only a start: check it on the video.</p>` },

  { id: "recipe", title: "② Cleaning: how it works", html: `
    <p>Cleaning never touches the original. The steps of the recipe run <b>in order</b> on a copy, and every point remembers what happened to it
      (<i>original, removed, interpolated, smoothed, corrected</i>). This is saved in the long table and summarised in the report.</p>
    <p>A good order: first <b>remove</b> bad points (likelihood, outside the frame, jumps, speed, skeleton), then <b>fill</b> short gaps
      (interpolation), and <b>smooth</b> last. Smoothing before removing would smear a wrong point over its neighbours.</p>
    <p>“Applies to” limits a step to some body parts – e.g. a stricter likelihood filter for the tail tip.</p>
    <p><b>Hand corrections</b> are applied after all steps and always win. Turn on <b>✎ Correct</b>, then drag a point, press <kbd>Delete</kbd>
      to remove it, <kbd>R</kbd> to give it its original position back, or click on the video to place the selected point where it was missing.</p>
    <p><b>👁 Compare</b> (on every step, and on automatically when you add a step or change its settings): the video and the plots show the
      data just <b>before</b> this step in grey and just <b>after</b> it in colour, the bar under the video says how many points it removed,
      filled or moved (on average and at most), and <b>⇢ biggest change</b> goes to the frame where it moved a point the most. Later steps and
      hand corrections are left out, so you see exactly what this step does. <b>✕ Stop comparing</b> brings back Original / Cleaned.</p>
    <div class="eg">Tip: look at the <i>speed</i> plot of a point before and after – jumps are tall spikes; good cleaning removes them without
      flattening real fast movements.</div>` },

  { id: "likelihood", title: "Step: Likelihood filter", html: STEP_DETAIL("Likelihood filter",
    "Removes the points the tracker itself was not sure about.",
    "Every point whose likelihood (score) is <b>below the threshold</b> loses its position (x, y become empty). Its likelihood stays as it was. Points of formats without likelihood are not affected.",
    [["Below", "the threshold, 0–1. Higher = stricter (more removed)."]],
    "Typical values: 0.6 – 0.9. Look at a few removed points (✕) on the video: if most of them were in fact right, lower the threshold.") },
  { id: "bounds", title: "Step: Outside the frame", html: STEP_DETAIL("Outside the frame",
    "Removes points that are outside the picture – or outside a box you choose (e.g. the arena).",
    "A point with x &lt; x from, x &gt; x to, y &lt; y from or y &gt; y to loses its position.",
    [["the video frame", "use 0 … width and 0 … height of the video"], ["x / y from – to", "your own box in pixels (y grows downwards)"]]) },
  { id: "jumps", title: "Step: Jump filter", html: STEP_DETAIL("Jump filter",
    "Removes sudden jumps: a point that is for one or a few frames somewhere else (on the other ear, on the wall…).",
    "For every point, TrackKit computes the <b>running median</b> of its x and of its y over the window (gaps are bridged for this). A median is not pulled away by a few wrong frames. When a point is <b>farther than the max distance</b> from this median position, it is removed.",
    [["Max distance", "in pixels. Smaller = stricter."], ["Median window", "frames (odd). It must be longer than twice the longest jump you want to catch: a 7-frame window catches jumps of up to 3 frames."]],
    "Fast real movements (a quick head turn) can also be far from the median: check removed points in fast moments.") },
  { id: "speed", title: "Step: Speed limit", html: STEP_DETAIL("Speed limit",
    "Removes points that would need an impossible speed to get there.",
    "Going forward in time, each point is compared with the <b>last good position</b> of the same body part. If it is farther than <i>max speed × frames in between</i>, it is removed and the next one is compared with the same good position. After a gap longer than “check gaps up to”, the next point is accepted as the new reference.",
    [["Max speed", "pixels per frame (speed in cm/s × scale ÷ fps)"], ["Check gaps up to", "frames"]],
    "Complements the jump filter for longer wrong stretches. If the very first frames are wrong, the following good ones can be removed – the jump filter doesn't have this problem.") },
  { id: "skeleton", title: "Step: Skeleton check", html: STEP_DETAIL("Skeleton check",
    "Uses the body: two connected body parts are always about the same distance apart.",
    "For every skeleton line (Display → Skeleton) the length is measured in every frame. When it differs from its median by more than <i>tolerance × MAD</i> (the robust spread, at least <i>at least</i> px), the <b>less sure</b> of the two points (lower likelihood) is removed.",
    [["Tolerance", "how many robust spreads are allowed (6 is lenient, 3 strict)"], ["At least", "never remove for length changes smaller than this (pixels)"]],
    "Works best with short, rigid segments (nose–ears, ears–head). Not for segments that really stretch (e.g. a tail).") },
  { id: "interpolate", title: "Step: Interpolation", html: STEP_DETAIL("Interpolation",
    "Fills short gaps – missing points, or points removed by the steps above.",
    "A gap is filled only when it is <b>not longer than the maximum</b> and has a valid point <b>before and after</b> it. Gaps at the start or end and longer gaps stay empty. Filled points are marked <i>interpolated</i>.",
    [["linear", "straight line between the two ends – safest"], ["pchip", "smooth curve through the neighbours that never overshoots"],
      ["cubic", "smooth spline; can overshoot on long gaps"], ["nearest", "copies the closest valid value"], ["Fill gaps up to", "frames; the seconds are shown next to it"]],
    "Keep gaps short (a fraction of a second): the longer the gap, the more the filled positions are guesses.") },
  { id: "smooth", title: "Step: Smoothing", html: STEP_DETAIL("Smoothing",
    "Reduces the small frame-to-frame jitter of the tracker.",
    "Each continuous stretch of a point (no gaps) is filtered separately, x and y independently; <b>gaps are never bridged</b> and stretches shorter than 3 frames stay as they are. Points that move by more than 0.01 px are marked <i>smoothed</i>.",
    [["Savitzky–Golay", "fits a small polynomial in a moving window – keeps the shape of quick movements; window 5–9 frames, order 2–3"],
      ["running median", "kills single spikes, makes steps"], ["Gaussian", "weighted mean with a bell curve, sigma in frames – very smooth"],
      ["running mean", "plain moving average"], ["Window", "frames (odd); the seconds are shown next to it"]],
    "Speeds and accelerations computed from unsmoothed points are very noisy: a light smoothing (Savitzky–Golay, ~0.15–0.3 s) is usual.") },
  { id: "kalman", title: "Step: Kalman filter", html: STEP_DETAIL("Kalman filter",
    "Smooths, fills short gaps and (optionally) replaces single wrong points in one step, using a simple model of how bodies move.",
    "Each point is followed with a <b>constant-velocity</b> model: from one frame to the next it keeps its speed, plus a random acceleration (<i>movement freedom</i>). Every tracked position is a measurement with an error (<i>measurement noise</i>); with <i>unsure points count less</i> the error is divided by the likelihood, so a point with likelihood 0.25 counts 4× less. A forward pass (Kalman filter) and a backward pass (Rauch–Tung–Striebel smoother) give the best estimate in every frame using the frames before <b>and</b> after. Positions that moved more than 0.01 px are marked <i>smoothed</i>; gaps up to the maximum between two valid points are filled (marked <i>interpolated</i>); with outlier replacement, points further than that many standard deviations from the prediction are ignored and replaced by the estimate (marked <i>interpolated</i>). Each coordinate is filtered separately (x, y and z for 3D).",
    [["Measurement noise", "pixels: how much the tracker wobbles. Larger = smoother."], ["Movement freedom", "px/frame²: how quickly speed can change. Larger = follows fast moves, smooths less."],
      ["Fill gaps up to", "frames; longer gaps stay empty"], ["Replace outliers", "standard deviations; 0 = off. 4–6 is a cautious value."]],
    "Use it instead of interpolation + smoothing, after the filters that remove bad points. The ratio of the two values matters most: noise 3 and freedom 1 is a gentle start; check fast movements in the speed plot.") },
  { id: "swap", title: "Step: Swap identities", html: STEP_DETAIL("Swap identities",
    "For several animals: the tracker sometimes swaps them (animal A gets B's points and vice versa).",
    "In the frames from–to, all points of the two animals are exchanged (positions, likelihoods and statuses). Find the start and end of a swap on the video and use “← here”. Add one step for each swap.",
    null, "Swaps belong to one video: they are not copied to other files by “Same recipe for other files”.") },

  { id: "variables", title: "③ Variables", html: `
    <p>Variables are computed from the <b>cleaned</b> points, after every change. They are saved in <code>…_variables.csv</code> (one column each,
      with frame and time) and summarised in the report.</p>
    <table>
      <tr><td><b>Speed</b></td><td>distance between consecutive frames × frame rate ÷ scale → cm/s (px/frame without frame rate and scale). Optional smoothing of the positions first.</td></tr>
      <tr><td><b>Acceleration</b></td><td>change of the speed per second.</td></tr>
      <tr><td><b>Distance</b></td><td>between two points (or from a fixed place).</td></tr>
      <tr><td><b>Direction A→B</b></td><td>angle of the line from A to B: 0° = to the right, 90° = up, ±180° = left (image y points down, so it is flipped).</td></tr>
      <tr><td><b>Joint angle A–B–C</b></td><td>the angle at B, 0–180°.</td></tr>
      <tr><td><b>Turning speed</b></td><td>how fast the direction A→B changes, °/s (unwrapped: no jump at ±180°).</td></tr>
      <tr><td><b>New point</b></td><td>the mean position of several points (e.g. ears + body = head centre). If some are missing, the others are used (unless “only when all points are there”).</td></tr>
      <tr><td><b>Distance travelled</b></td><td>running total of the distance moved.</td></tr>
      <tr><td><b>In a zone</b></td><td>1 inside a rectangle / circle you draw on the video, 0 outside – the mean is the share of time inside.</td></tr>
      <tr><td><b>Formula</b></td><td>your own; see the ⓘ next to it.</td></tr>
    </table>
    <p>A frame without a position gives an empty value (not 0). With 3D data, speeds, distances and joint angles are in 3D.</p>
    <h4>Zones</h4>
    <p>As soon as there is a zone, the <b>Zones</b> card shows for each one: time inside, share of time, number of entries, the time of the
      first visit and of the first entry, and the mean visit length. A visit must last at least the frames you set (default 1); absences
      shorter than that don't end it. Saved as <code>…_zones.csv</code> and in the report.</p>
    <h4>Heatmap</h4>
    <p>Where a point spent its time, over the median picture of the video. Choose the point (a centroid is usually best), the number of
      squares and the smoothing. Saved as <code>…_heatmap.png</code>.</p>
    <h4>Align to the animal</h4>
    <p>Display → <i>Align to the animal</i> turns the view so that the animal always faces up (centre and facing point of your choice);
      ④ Save → <i>egocentric table</i> writes every point in the animal's own coordinates (forward, left).</p>` },

  { id: "save", title: "④ Saving and the report", html: `
    <p>Everything goes into <code>trackkit/</code> next to the tracking file:</p>
    <ul>
      <li><code>…_clean.csv</code> – the cleaned data in DeepLabCut format (DeepLabCut, YOLO and tables) or <code>…_clean.analysis.h5</code> for
        SLEAP (a copy of the original file with the cleaned coordinates). Empty cell = no position.</li>
      <li><code>…_clean_long.csv</code> (option) – one row per frame and point with its <b>status</b> (original / removed / interpolated / smoothed / manual).</li>
      <li><code>…_variables.csv</code> – your variables with frame and time.</li>
      <li><code>…_report.md</code> – what was done, in which order, with which settings, how many points each step changed, a table per body part.
        Paste it into your methods / lab notebook.</li>
      <li><code>…_recipe.json</code> – the recipe and variables, to load on another file (④ → Load a recipe).</li>
      <li><code>….trackkit.json</code> – your work, saved automatically while you work.</li>
      <li><code>…_clean.nwb</code> – with <i>NWB (ndx-pose)</i>: one PoseEstimation per animal, a series per body part, likelihood as confidence.</li>
      <li><code>…_zones.csv</code>, <code>…_heatmap.png</code>, <code>…_egocentric.csv</code> – when you have zones / tick the options.</li>
    </ul>
    <h4>🎬 Video with the points</h4>
    <p>Writes an .mp4 of a range of frames with the points drawn as they look in TrackKit (handy for talks and to show what cleaning did).
      Choose cleaned or original points, the size (smaller = faster) and the speed.</p>
    <h4>🏷 Frames to label again</h4>
    <p>Takes the frames where the tracking was worst (most unsure, missing and jumping points, at least N frames apart) and saves them
      as images in DeepLabCut's <code>labeled-data/&lt;video&gt;</code> layout with a <code>CollectedData</code> csv that already
      contains the points – you only correct them, then retrain. Follow <code>README_DeepLabCut.txt</code> in
      <code>trackkit/for_deeplabcut</code>. The scorer name is read from the project's <code>config.yaml</code> when it is found
      above the data.</p>` },

  { id: "app", title: "App, updates, troubleshooting", html: `
    <p>TrackKit runs on your computer (Python); the window is a browser page at <code>http://127.0.0.1:5057</code>. Nothing is uploaded.</p>
    <p><b>As an app</b>: Settings → Install TrackKit as an app (Chrome, Edge or Brave), or create a start icon.</p>
    <p><b>Updates</b>: TrackKit checks GitHub for a new version and installs it (Settings → Updates). A copy made with <code>git clone</code>
      updates itself with <code>git pull</code> every time it starts.</p>
    <h4>Problems</h4>
    <ul><li><b>The video doesn't open</b>: TrackKit reads videos with OpenCV (mp4, avi, mov, mkv…). Very unusual codecs may fail – convert with ffmpeg / CropKit.</li>
      <li><b>Points are shifted</b> compared with the video: the tracking was made on a cropped or resized video – open it with that video.</li>
      <li><b>Playing is jerky</b>: lower Settings → Video frames → max width, or use a smaller speed.</li>
      <li><b>“Port 5057 is used”</b>: TrackKit is already running – or start it with <code>python app.py --port 5058</code>.</li></ul>` },
];
