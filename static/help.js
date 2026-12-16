/* TrackKit – the guide (Help window) and the small "i" explanations. */
"use strict";

const TIPS = {
  thr: "The <b>likelihood</b> (DeepLabCut) or <b>score</b> (SLEAP) is how sure the tracker was about each point, 0–1. Points below this value count as <b>unsure</b> in the check, are drawn hollow in <i>Original</i> view, and are the default threshold of the Likelihood filter. 0.6 is a common choice; DeepLabCut's own default is 0.6, many labs use 0.9.",
  jump: "A <b>jump</b> is a move between two frames that is much bigger than usual. Empty = automatic, separately for every point: its typical move per frame + 12 × its robust spread (MAD), at least 5 px. Type a number to use the same limit (pixels per frame) for all points.",
  score: "A rough summary: 100 minus the share of missing and unsure points, minus a penalty for jumps. Useful to compare files and to see what cleaning did – not a scientific measure.",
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
      <li><b>① Check</b>: a quality table per body part and a list of problems (unsure points, gaps, jumps, odd skeleton lengths).
        Problems are red on the timeline; click one to go there. <kbd>[</kbd> <kbd>]</kbd> jump to the previous / next problem.</li>
      <li><b>② Clean</b>: build a recipe of steps (or let TrackKit suggest one). Each step says how many points it changed.
        Fix single frames by hand with <b>✎ Correct</b>.</li>
      <li><b>③ Variables</b>: speed, distances, angles, body centre, zones, formulas.</li>
      <li><b>④ Save</b>: cleaned data (same format as the original), the variables, and a report that lists every change.
        The same recipe can be applied to all other files of the folder.</li>
    </ol>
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
    <p>A frame without a position gives an empty value (not 0).</p>` },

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
    </ul>` },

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
