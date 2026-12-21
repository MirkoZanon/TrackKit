/* TrackKit – browser interface. Talks to the local Python server (app.py). */
"use strict";
const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => [...r.querySelectorAll(s)];

async function api(path, body, method) {
  const opt = body === undefined ? { method: method || "GET" }
    : { method: method || "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) };
  const r = await fetch(path, opt);
  let data = {};
  try { data = await r.json(); } catch (_) { /* empty */ }
  if (r.status === 404 && path.startsWith("/api/") && (!data.error || /^404 Not Found/.test(data.error))) {
    needsRestart(); throw new Error("TrackKit was updated while it was running – please restart it.");
  }
  if (!r.ok) throw new Error(data.error || `${r.status} ${r.statusText}`);
  return data;
}
async function apiBin(path) {
  const r = await fetch(path, { cache: "no-store" });
  if (!r.ok) { let e = ""; try { e = (await r.json()).error; } catch (_) { /* */ } throw new Error(e || r.statusText); }
  return { buf: await r.arrayBuffer(), headers: r.headers };
}
function needsRestart() {
  if (document.getElementById("restartBar")) return;
  const bar = document.createElement("div");
  bar.id = "restartBar"; bar.className = "restartbar";
  bar.innerHTML = `<b>TrackKit was updated while it was running.</b> Restart it to use the new version.
    <button class="primary" id="btnRestartNow">↻ Restart TrackKit</button>`;
  document.body.appendChild(bar);
  document.getElementById("btnRestartNow").onclick = async () => {
    bar.innerHTML = "Restarting… this window reloads by itself.";
    try { await fetch("/api/update/restart", { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" }); }
    catch (_) { /* already going down */ }
    let down = false;
    const iv = setInterval(async () => {
      try { await fetch("/api/ping", { cache: "no-store" }); if (down) { clearInterval(iv); location.reload(); } }
      catch (_) { down = true; }
    }, 800);
    setTimeout(() => { clearInterval(iv); location.reload(); }, 15000);
  };
}
const qs = (o) => new URLSearchParams(o).toString();
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const fmtBytes = (b) => b > 1e9 ? (b / 1e9).toFixed(2) + " GB" : b > 1e6 ? (b / 1e6).toFixed(1) + " MB" : Math.round(b / 1e3) + " kB";
const pct = (f, d = 1) => (f * 100).toFixed(d) + " %";
const baseName = (p) => String(p).replace(/[\\/]+$/, "").split(/[\\/]/).pop() || p;
const fmtNum = (v, d = 3) => v == null || !isFinite(v) ? "–" : Math.abs(v) >= 1000 ? v.toFixed(0) : Number(v.toPrecision(d)).toString();
const clamp = (v, a, b) => Math.max(a, Math.min(b, v));
const uid = () => Math.random().toString(36).slice(2, 10);
function debounce(fn, ms) { let t; return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); }; }

let toastTimer;
function toast(msg, err = false, ms = 3800) {
  const t = $("#toast");
  t.innerHTML = msg; t.classList.toggle("err", err); t.classList.remove("hidden");
  clearTimeout(toastTimer); toastTimer = setTimeout(() => t.classList.add("hidden"), ms);
}
function busy(on, text = "Loading…") { $("#busy").classList.toggle("hidden", !on); $("#busyText").textContent = text; }

// status bits (same as processing.py)
const MISSING = 1, REMOVED = 2, INTERP = 4, SMOOTHED = 8, MANUAL = 16;
const PALETTE = ["#ffcf3f", "#ff6b6b", "#4dabf7", "#69db7c", "#da77f2", "#ff922b", "#3bc9db", "#f783ac", "#a9e34b",
  "#9775fa", "#ffa94d", "#63e6be", "#e599f7", "#74c0fc", "#ffd43b", "#ff8787"];

// ============================================================================ state
const S = {
  sys: null, settings: null, folder: null, scan: null,
  sid: null, meta: null, n: 0, T: 0, tracks: [], nb: 1,
  raw: null, clean: null, st: null,
  vars: { ids: [], points: [], V: null, P: null }, varInfo: [],
  reports: [], summary: null, manualCount: 0,
  quality: null, events: [],
  frame: 0, playing: false,
  visible: new Set(), sel: 0,
  steps: [], varDefs: [], calib: {}, skeleton: [], display: {},
  mode: "clean", editing: false, measuring: null, zoneDraw: null,
  plotRange: null, plotRows: { x: true, y: true, p: true, v: false },
};
const DISPLAY_DEFAULTS = { size: 5, colorBy: "part", trail: 0, names: false, hideLow: false, skeleton: true, zones: true,
  bright: 0, contrast: 1, gray: false, dim: 0, hidden: [], plane: "xy", ego: { on: false, origin: "", heading: "" } };
const fps = () => S.meta && S.meta.fps;
const vframe = (i) => (S.meta && S.meta.frames ? S.meta.frames[i] : i);
const thr = () => +S.settings.likelihood_threshold;

// data access
// While one step is compared (S.cmp), "original" means the data just BEFORE that step and "cleaned" the data
// just AFTER it – so every view, plot and number shows exactly what that one step does.
const RB = () => (S.cmp ? S.cmp.before : S.raw), CB = () => (S.cmp ? S.cmp.after : S.clean);
const RX = (i, t) => RB()[(i * S.T + t) * 3], RY = (i, t) => RB()[(i * S.T + t) * 3 + 1], RP = (i, t) => RB()[(i * S.T + t) * 3 + 2];
const CX = (i, t) => CB()[(i * S.T + t) * 2], CY = (i, t) => CB()[(i * S.T + t) * 2 + 1];
const ST = (i, t) => (S.cmp ? S.cmp.st : S.st)[i * S.T + t];
const ptX = (i, t, raw) => raw ? RX(i, t) : CX(i, t);
const ptY = (i, t, raw) => raw ? RY(i, t) : CY(i, t);
const indOf = (t) => Math.floor(t / S.nb), bpOf = (t) => t % S.nb;
function colorOf(t) {
  if (S.display.colorBy === "ind" && S.meta.individuals.length > 1) return PALETTE[indOf(t) % PALETTE.length];
  return PALETTE[bpOf(t) % PALETTE.length];
}

// ============================================================================ home: open folders
function showHome() {
  stopPlay();
  $("#home").classList.remove("hidden"); $("#work").classList.add("hidden");
  $("#dsNav").classList.add("hidden");
  $("#folderPill").classList.add("hidden");
}
function showWork() {
  $("#home").classList.add("hidden"); $("#work").classList.remove("hidden");
  $("#dsNav").classList.remove("hidden");
  if (S.folder) { $("#folderPill").classList.remove("hidden"); $("#folderName").textContent = baseName(S.folder); }
  requestAnimationFrame(() => { resizeAll(); fitView(); drawAll(); });
}
function fillRecent(list) {
  const el = $("#recentList");
  el.innerHTML = (list || []).length ? "" : '<span class="small muted">nothing yet</span>';
  (list || []).forEach((p) => {
    const b = document.createElement("button");
    b.innerHTML = `📁 ${esc(baseName(p))}<small>${esc(p)}</small>`;
    b.title = p; b.onclick = () => openPath(p);
    el.appendChild(b);
  });
}
async function openPath(path) {
  if (!path) return;
  busy(true, "Searching for tracking files…");
  try {
    const d = await api("/api/open", { path });
    S.folder = d.folder; S.scan = d;
    S.settings.recent_folders = [path, ...(S.settings.recent_folders || []).filter((p) => p !== path)].slice(0, 10);
    fillRecent(S.settings.recent_folders);
    renderDsList();
    fillDsSelect();
    if (d.datasets.length === 1) { await loadDataset(d.datasets[0].id); return; }
    if (!d.datasets.length) toast("No tracking files found in this folder (DeepLabCut, SLEAP, YOLO pose or tables with x / y columns).", true, 8000);
    showHome();
  } catch (e) { toast(e.message, true, 8000); }
  finally { busy(false); }
}
function renderDsList() {
  const d = S.scan; if (!d) return;
  $("#dsListBox").classList.remove("hidden");
  $("#dsListTitle").textContent = `${d.datasets.length} tracking file${d.datasets.length === 1 ? "" : "s"} in ${baseName(d.folder)}`;
  const f = ($("#dsFilter").value || "").toLowerCase();
  $("#dsRows").innerHTML = d.datasets.filter((x) => !f || (x.rel + x.label).toLowerCase().includes(f)).map((x) => `
    <tr class="row" data-id="${x.id}">
      <td class="lab">${esc(x.label)}${x.saved ? '<span class="tag saved" title="You worked on this file before: your recipe is loaded">✓ work saved</span>' : ""}
        ${(x.tags || []).map((t) => `<span class="tag">${esc(t)}</span>`).join("")}</td>
      <td class="file" title="${esc(x.path)}">${esc(x.rel)}${x.also && x.also.length ? ' <span class="tag" title="The same data also as .h5">+ .h5</span>' : ""}</td>
      <td class="small">${esc(x.format)}</td>
      <td class="r small">${x.frames != null ? x.frames.toLocaleString() : "–"}</td>
      <td class="r small">${x.bodyparts != null ? x.bodyparts + (x.individuals > 1 ? " × " + x.individuals : "") : "–"}</td>
      <td>${x.video ? `<span class="tag ok" title="${esc(x.video)}">🎞 ${esc(baseName(x.video))}</span>` : '<span class="tag no">no video</span>'}</td>
      <td><button class="small primary">Open</button></td></tr>`).join("");
  $$("#dsRows tr.row").forEach((tr) => (tr.onclick = () => loadDataset(tr.dataset.id)));
  const extra = [];
  if (d.videos_without_data.length) extra.push(`Videos without tracking data: ${d.videos_without_data.map((v) => esc(baseName(v))).join(", ")}`);
  d.skipped.forEach((s) => extra.push(`${esc(baseName(s.path))}: ${esc(s.why)}`));
  $("#dsExtra").innerHTML = extra.map((e) => `<p>${e}</p>`).join("");
}
$("#dsFilter").oninput = renderDsList;
$("#btnRescan").onclick = () => S.folder && openPath(S.scan.opened || S.folder);
$("#btnOpenFolder").onclick = async () => {
  const d = await api("/api/pick-folder", { prompt: "Choose the folder with your tracking files (and videos)" }).catch((e) => toast(e.message, true));
  if (d && d.path) openPath(d.path);
};
$("#btnOpenFile").onclick = async () => {
  const d = await api("/api/pick-file", { prompt: "Choose a tracking file (.csv or .h5)" }).catch((e) => toast(e.message, true));
  if (d && d.path) openPath(d.path);
};
$("#pathInput").onkeydown = (e) => { if (e.key === "Enter") openPath(e.target.value.trim()); };
$("#btnHome").onclick = () => { showHome(); if (S.scan) renderDsList(); };
$("#folderPill").onclick = () => { showHome(); renderDsList(); };
function fillDsSelect() {
  const sel = $("#dsSelect");
  sel.innerHTML = (S.scan ? S.scan.datasets : []).map((x) => `<option value="${x.id}">${esc(x.label)} – ${esc(baseName(x.rel))}</option>`).join("");
  if (S.sid) sel.value = S.sid;
}
$("#dsSelect").onchange = (e) => loadDataset(e.target.value);
function stepDataset(d) {
  const l = S.scan ? S.scan.datasets : []; const i = l.findIndex((x) => x.id === S.sid);
  if (i < 0) return; const j = i + d; if (j >= 0 && j < l.length) loadDataset(l[j].id);
}
$("#dsPrev").onclick = () => stepDataset(-1);
$("#dsNext").onclick = () => stepDataset(1);

// ============================================================================ loading a dataset
async function loadDataset(id) {
  stopPlay();
  busy(true, "Reading the tracking data…");
  try {
    const d = await api("/api/load", { id });
    const m = d.meta;
    S.cmp = null; S.cmpWant = null; S.modeBeforeCmp = null; S.reference = d.meta.reference || null;
    S.sid = id; S.meta = m; S.n = m.n; S.tracks = m.tracks; S.T = m.tracks.length; S.nb = m.bodyparts.length;
    const st = m.state || {};
    S.steps = st.steps || []; S.varDefs = st.variables || []; S.calib = st.calib || {};
    S.skeleton = st.skeleton || []; S.display = { ...DISPLAY_DEFAULTS, ...(st.display || {}) };
    S.display.ego = { ...DISPLAY_DEFAULTS.ego, ...(S.display.ego || {}) }; S.analysis = st.analysis || {}; S.ego = null;
    S.visible = new Set(S.tracks.map((_, t) => t).filter((t) => !(S.display.hidden || []).includes(S.tracks[t])));
    S.sel = 0; S.frame = 0; S.plotRange = null; S.quality = null; S.events = [];
    S.frameCache.clear(); S.lastImg = null;
    applyReports(d);
    const raw = await apiBin(`/api/raw/${id}`);
    S.raw = new Float32Array(raw.buf);
    await fetchClean();
    await fetchVars();
    fillDsSelect();
    renderPoints(); renderSteps(); renderVars(); renderDisplay(); renderExport(); renderCalib(); renderPlane(); renderEgo(); renderZones();
    $("#noVideo").classList.toggle("hidden", !!m.video || m.dims === 3);
    $("#videoName").textContent = m.video ? m.video.name : "no video";
    $("#frameNum").max = S.n - 1;
    showWork();
    if (m.notes && m.notes.length) toast(m.notes.map(esc).join("<br>"), false, 9000);
    await runCheck();
    setFrame(0, true);
    setSaved(true);
  } catch (e) { toast(e.message, true, 9000); }
  finally { busy(false); }
}
function applyReports(d) {
  if (d.reports) S.reports = d.reports;
  if (d.summary) S.summary = d.summary;
  if (d.manual_count != null) S.manualCount = d.manual_count;
  if (d.manual) S.manual = d.manual;
  if (d.vars) S.varInfo = d.vars;
}
async function fetchClean() {
  const b = await apiBin(`/api/clean/${S.sid}`);
  const nxy = S.n * S.T * 2;
  S.clean = new Float32Array(b.buf, 0, nxy);
  S.st = new Uint8Array(b.buf, nxy * 4, S.n * S.T);
  S.speedCache = null;
}
async function fetchVars() {
  const b = await apiBin(`/api/vars/${S.sid}`);
  const h = JSON.parse(b.headers.get("X-Vars") || '{"ids":[],"points":[]}');
  const nv = h.ids.length, np = h.points.length;
  S.vars = { ids: h.ids, points: h.points, V: new Float32Array(b.buf, 0, S.n * nv), P: new Float32Array(b.buf, S.n * nv * 4, S.n * np * 2) };
  S.varRange = {};
}
function setSaved(ok) {
  $("#saveState").textContent = ok ? "✓ work saved" : "⚠ not saved (folder is read-only?)";
  $("#saveState").title = ok ? `Recipe, corrections and settings are saved in ${S.meta.out_dir}` : "TrackKit could not write in the data folder.";
}

// ============================================================================ points list (left)
function renderPoints() {
  const m = S.meta, q = S.quality;
  const multi = m.individuals.length > 1;
  let html = "";
  S.tracks.forEach((name, t) => {
    if (multi && bpOf(t) === 0) html += `<div class="ptgroup">${esc(m.individuals[indOf(t)])}
      <button class="linklike small" data-ind="${indOf(t)}">toggle</button></div>`;
    const r = q && q.tracks[t];
    let badge = "";
    if (r) {
      const bad = r.low + r.missing;
      const cls = bad < 0.02 && r.jumps < 5 ? "good" : bad < 0.1 ? "mid" : "bad";
      badge = `<span class="q ${cls}" title="unsure or missing: ${pct(bad)} · jumps: ${r.jumps}">${pct(1 - bad, 0)}</span>`;
    }
    html += `<div class="pt ${t === S.sel ? "sel" : ""}" data-t="${t}">
      <input type="checkbox" ${S.visible.has(t) ? "checked" : ""} title="Show on the video">
      <span class="dot" style="background:${colorOf(t)}"></span>
      <span class="nm" title="${esc(name)}">${esc(m.bodyparts[bpOf(t)])}</span>${badge}</div>`;
  });
  if (S.vars.points.length) {
    html += '<div class="ptgroup">new points <span class="info" data-help="virtual">i</span></div>';
    S.vars.points.forEach((p) => { html += `<div class="pt"><span></span><span class="dot virt" style="background:#fff;border:2px solid #333"></span><span class="nm">${esc(p)}</span></div>`; });
  }
  $("#ptList").innerHTML = html;
  $$("#ptList .pt[data-t]").forEach((el) => {
    const t = +el.dataset.t;
    el.querySelector("input").onclick = (e) => { e.stopPropagation(); toggleVisible(t, e.target.checked); };
    el.onclick = () => selectTrack(t);
  });
  $$("#ptList [data-ind]").forEach((b) => (b.onclick = () => {
    const k = +b.dataset.ind, ts = S.tracks.map((_, t) => t).filter((t) => indOf(t) === k);
    const on = !ts.every((t) => S.visible.has(t));
    ts.forEach((t) => (on ? S.visible.add(t) : S.visible.delete(t)));
    saveHidden(); renderPoints(); drawViewer();
  }));
  const v = m.video;
  $("#dsFacts").innerHTML = `${esc(m.format)} · ${S.n.toLocaleString()} frames${fps() ? ` · ${fps()} fps` : ""}<br>` +
    (v ? `${v.width}×${v.height} px video` : "no video") + (m.has_likelihood ? "" : "<br>no likelihood in this format");
}
function toggleVisible(t, on) { on ? S.visible.add(t) : S.visible.delete(t); saveHidden(); drawViewer(); }
const saveHidden = debounce(() => { S.display.hidden = S.tracks.filter((_, t) => !S.visible.has(t)); saveDisplay(); }, 400);
$("#ptAll").onclick = () => { S.tracks.forEach((_, t) => S.visible.add(t)); saveHidden(); renderPoints(); drawViewer(); };
$("#ptNone").onclick = () => { S.visible.clear(); saveHidden(); renderPoints(); drawViewer(); };
function selectTrack(t) {
  S.sel = t;
  $$("#ptList .pt[data-t]").forEach((el) => el.classList.toggle("sel", +el.dataset.t === t));
  $$("#qTable tr[data-t]").forEach((el) => el.classList.toggle("sel", +el.dataset.t === t));
  S.speedCache = null;
  if ($("#evSel").checked) renderEvents();
  drawAll();
}

// ============================================================================ viewer
const VC = $("#vcanvas"), vctx = VC.getContext("2d");
// VIEW: how the picture is placed in the viewer (zoom s, offset ox/oy). atFit = still showing the whole picture:
// a change of the viewer's size then fits it again; once you zoomed or moved, your zoom and position are kept.
const VIEW = { s: 1, ox: 0, oy: 0, fit: 0, atFit: true, W: 0, H: 0 };
S.frameCache = new Map(); S.inflight = new Map(); S.lastImg = null;
let DPR = window.devicePixelRatio || 1;
function resizeCanvas(cv) {
  DPR = window.devicePixelRatio || 1;
  const r = cv.getBoundingClientRect();
  const w = Math.max(1, Math.round(r.width * DPR)), h = Math.max(1, Math.round(r.height * DPR));
  if (cv.width !== w || cv.height !== h) { cv.width = w; cv.height = h; return true; }
  return false;
}
function world() {   // the coordinate box shown: the video frame, or the area the points cover
  const v = S.meta && S.meta.video;
  if (v && v.width) return [0, 0, v.width, v.height];
  const e = (S.meta && S.meta.extent) || [0, 0, 100, 100];
  const pad = Math.max(20, 0.08 * Math.max(e[2] - e[0], e[3] - e[1]));
  return [e[0] - pad, e[1] - pad, e[2] + pad, e[3] + pad];
}
function fitView() {
  const W = VC.width / DPR, H = VC.height / DPR, [x0, y0, x1, y1] = world();
  const s = Math.min(W / (x1 - x0), (H - 34) / (y1 - y0)) * 0.98;
  VIEW.s = s; VIEW.ox = (W - (x1 - x0) * s) / 2 - x0 * s; VIEW.oy = 34 + (H - 34 - (y1 - y0) * s) / 2 - y0 * s; VIEW.fit = s;
  VIEW.atFit = true; VIEW.W = W; VIEW.H = H;
  $("#zoomPct").textContent = "fit";
}
function keepView() {   // the viewer changed size: keep your zoom and the spot in the middle
  const W = VC.width / DPR, H = VC.height / DPR;
  if (VIEW.atFit || !VIEW.fit || !VIEW.W) { fitView(); return; }
  const rel = VIEW.s / VIEW.fit;
  const cx = (VIEW.W / 2 - VIEW.ox) / VIEW.s, cy = (VIEW.H / 2 - VIEW.oy) / VIEW.s;
  const [x0, y0, x1, y1] = world();
  VIEW.fit = Math.min(W / (x1 - x0), (H - 34) / (y1 - y0)) * 0.98;
  VIEW.s = VIEW.fit * rel; VIEW.ox = W / 2 - cx * VIEW.s; VIEW.oy = H / 2 - cy * VIEW.s; VIEW.W = W; VIEW.H = H;
}
// "Align to the animal": the picture is turned around the centre point so that the animal faces up.
// S.ego = { ox, oy, cos, sin, cx, cy } for the frame shown (null = normal view)
function egoMap(x, y) { const e = S.ego; if (!e) return [x, y]; const dx = x - e.ox, dy = y - e.oy; return [e.cx + dx * e.cos - dy * e.sin, e.cy + dx * e.sin + dy * e.cos]; }
function egoUnmap(x, y) { const e = S.ego; if (!e) return [x, y]; const dx = x - e.cx, dy = y - e.cy; return [e.ox + dx * e.cos + dy * e.sin, e.oy - dx * e.sin + dy * e.cos]; }
const toScr = (x, y) => { [x, y] = egoMap(x, y); return [VIEW.ox + x * VIEW.s, VIEW.oy + y * VIEW.s]; };
const toWorld = (sx, sy) => egoUnmap((sx - VIEW.ox) / VIEW.s, (sy - VIEW.oy) / VIEW.s);
function namedPoint(name, i, raw) {   // x, y of a point by name (track, body part of the only animal, or a new point)
  let t = S.tracks.indexOf(name);
  if (t < 0 && S.meta.individuals.length === 1) t = S.meta.bodyparts.indexOf(name);
  if (t >= 0) return [ptX(i, t, raw), ptY(i, t, raw)];
  const k = S.vars.points.indexOf(name), np = S.vars.points.length;
  if (k >= 0) return [S.vars.P[(i * np + k) * 2], S.vars.P[(i * np + k) * 2 + 1]];
  return [NaN, NaN];
}
function updateEgo() {
  const e = S.display.ego;
  if (!e || !e.on || !e.origin || !e.heading || S.measuring || S.zoneDraw) { S.ego = null; return; }
  const raw = S.mode === "raw";
  const [ox, oy] = namedPoint(e.origin, S.frame, raw), [hx, hy] = namedPoint(e.heading, S.frame, raw);
  if (!isFinite(ox) || !isFinite(hx) || (ox === hx && oy === hy)) return;     // keep the last good one
  const [x0, y0, x1, y1] = world();
  const phi = -Math.PI / 2 - Math.atan2(hy - oy, hx - ox);
  S.ego = { ox, oy, cos: Math.cos(phi), sin: Math.sin(phi), phi, cx: (x0 + x1) / 2, cy: (y0 + y1) / 2 };
}
function zoomAt(f, sx, sy) {
  const ns = clamp(VIEW.s * f, VIEW.fit * 0.5, VIEW.fit * 40);
  VIEW.ox = sx - (sx - VIEW.ox) * ns / VIEW.s; VIEW.oy = sy - (sy - VIEW.oy) * ns / VIEW.s; VIEW.s = ns; VIEW.atFit = false;
  $("#zoomPct").textContent = Math.round(VIEW.s / VIEW.fit * 100) + "%";
  drawViewer();
}
$$(".zoomctl button").forEach((b) => (b.onclick = () => {
  const W = VC.width / DPR, H = VC.height / DPR;
  if (b.dataset.z === "fit") { fitView(); drawViewer(); } else zoomAt(b.dataset.z === "+" ? 1.5 : 1 / 1.5, W / 2, H / 2);
}));

function frameUrl(i) {
  const d = S.display;
  return `/api/frame/${S.sid}?` + qs({ i: vframe(i), w: S.settings.frame_width || 1280, g: d.gray ? 1 : 0, c: d.contrast, b: d.bright });
}
function loadFrame(i) {
  if (!S.meta.video) return Promise.resolve(null);
  const key = frameUrl(i);
  if (S.frameCache.has(key)) return Promise.resolve(S.frameCache.get(key));
  if (S.inflight.has(key)) return S.inflight.get(key);
  const p = new Promise((res) => {
    const img = new Image();
    img.onload = () => {
      S.frameCache.set(key, img); S.inflight.delete(key);
      if (S.frameCache.size > 260) S.frameCache.delete(S.frameCache.keys().next().value);
      res(img);
    };
    img.onerror = () => { S.inflight.delete(key); res(null); };
    img.src = key;
  });
  S.inflight.set(key, p);
  return p;
}
const cachedFrame = (i) => S.frameCache.get(frameUrl(i));

function setFrame(i, force = false) {
  i = clamp(Math.round(i), 0, S.n - 1);
  if (i === S.frame && !force) return;
  S.frame = i;
  $("#frameNum").value = vframe(i);
  $("#frameTime").textContent = fps() ? fmtClock(vframe(i) / fps()) : "";
  const img = cachedFrame(i);
  if (img) S.lastImg = img;
  else if (S.meta.video) loadFrame(i).then((im) => { if (im && S.frame === i) { S.lastImg = im; drawViewer(); } });
  drawViewer(); drawCursor(); drawTimeline(); updateProbHere();
  if (!S.playing) { const r = S.plotRange; if (r && (i < r[0] || i > r[1])) { const w = r[1] - r[0]; S.plotRange = [clamp(i - w / 2, 0, S.n - 1 - w), clamp(i - w / 2, 0, S.n - 1 - w) + w]; drawPlots(); } }
}
function fmtClock(s) { const m = Math.floor(s / 60); const x = s - m * 60; return `${m}:${x.toFixed(2).padStart(5, "0")}`; }

function drawViewer() {
  if (!S.meta) return;
  const W = VC.width, H = VC.height, c = vctx;
  c.setTransform(1, 0, 0, 1, 0, 0);
  c.fillStyle = "#1d2226"; c.fillRect(0, 0, W, H);
  c.setTransform(DPR, 0, 0, DPR, 0, 0);
  const [x0, y0, x1, y1] = world();
  const v = S.meta.video;
  const img = cachedFrame(S.frame) || S.lastImg;
  updateEgo();
  c.save(); c.translate(VIEW.ox, VIEW.oy); c.scale(VIEW.s, VIEW.s);
  if (S.ego) { c.translate(S.ego.cx, S.ego.cy); c.rotate(S.ego.phi); c.translate(-S.ego.ox, -S.ego.oy); }
  if (v && img) {
    c.imageSmoothingEnabled = VIEW.s / VIEW.fit < 3;
    c.drawImage(img, 0, 0, v.width, v.height);
    if (S.display.dim > 0) { c.fillStyle = `rgba(0,0,0,${S.display.dim})`; c.fillRect(0, 0, v.width, v.height); }
  } else {
    c.fillStyle = "#262c31"; c.fillRect(x0, y0, x1 - x0, y1 - y0);
    c.strokeStyle = "rgba(255,255,255,.06)"; c.lineWidth = 1 / VIEW.s;
    const step = niceStep((x1 - x0) / 10);
    c.beginPath();
    for (let x = Math.ceil(x0 / step) * step; x < x1; x += step) { c.moveTo(x, y0); c.lineTo(x, y1); }
    for (let y = Math.ceil(y0 / step) * step; y < y1; y += step) { c.moveTo(x0, y); c.lineTo(x1, y); }
    c.stroke();
  }
  c.restore();
  drawOverlay(c);
  const i = S.frame;
  const parts = [`frame ${vframe(i)}`];
  const t = S.sel;
  if (S.T) {
    const st = ST(i, t), p = RP(i, t);
    const ax = S.meta.plane || "xy", flip = ax[1] === "z" ? -1 : 1;
    parts.push(`<b>${esc(S.tracks[t])}</b> ${isFinite(CX(i, t)) ? `${ax[0]} ${CX(i, t).toFixed(1)}, ${ax[1]} ${(flip * CY(i, t)).toFixed(1)}` : "—"}` +
      (isFinite(p) ? ` · p ${p.toFixed(2)}` : "") + (st ? ` · ${statusWords(st)}` : ""));
  }
  $("#vinfo").innerHTML = parts.join(" · ");
}
function niceStep(r) { const p = Math.pow(10, Math.floor(Math.log10(r))); const m = r / p; return (m < 1.5 ? 1 : m < 3.5 ? 2 : m < 7.5 ? 5 : 10) * p; }
function statusWords(s) { return [[MISSING, "missing"], [REMOVED, "removed"], [INTERP, "interpolated"], [SMOOTHED, "smoothed"], [MANUAL, "corrected"]].filter(([b]) => s & b).map(([, w]) => w).join(", "); }

function drawOverlay(c) {
  const i = S.frame, d = S.display, mode = S.mode, sz = +d.size, th = thr();
  const raw = mode === "raw";
  const vis = [...S.visible];
  const pos = (ii, t) => [ptX(ii, t, raw), ptY(ii, t, raw)];
  // zones
  if (d.zones && (S.meta.plane || "xy") === "xy") for (const vd of S.varDefs) {
    if (vd.type !== "zone") continue;
    const p = vd.params || {};
    c.save(); c.setLineDash([6, 4]); c.strokeStyle = "rgba(255,255,255,.75)"; c.lineWidth = 1.5; c.fillStyle = "rgba(18,138,134,.12)";
    c.beginPath();
    if (p.shape === "circle") { const [sx, sy] = toScr(+p.cx, +p.cy); c.arc(sx, sy, +p.r * VIEW.s, 0, Math.PI * 2); }
    else { const [ax, ay] = toScr(+p.x0, +p.y0), [bx, by] = toScr(+p.x1, +p.y1); c.rect(ax, ay, bx - ax, by - ay); }
    c.fill(); c.stroke(); c.setLineDash([]);
    c.fillStyle = "#fff"; c.font = "11px sans-serif";
    const [lx, ly] = p.shape === "circle" ? toScr(+p.cx - +p.r, +p.cy - +p.r) : toScr(+p.x0, +p.y0);
    c.fillText(vd.name, lx + 4, ly + 13); c.restore();
  }
  // trails
  if (+d.trail > 0) {
    const L = Math.min(+d.trail, 3000), a0 = Math.max(0, i - L);
    if (mode === "both") {                           // the original / "before" path in grey, under the coloured one
      c.strokeStyle = "rgba(225,230,235,.75)"; c.lineWidth = Math.max(1, sz * 0.3); c.setLineDash([4, 3]);
      for (const t of vis) {
        c.beginPath(); let pen = false;
        for (let k = a0; k <= i; k++) {
          const x = RX(k, t), y = RY(k, t);
          if (!isFinite(x)) { pen = false; continue; }
          const [sx, sy] = toScr(x, y);
          if (pen) c.lineTo(sx, sy); else { c.moveTo(sx, sy); pen = true; }
        }
        c.stroke();
      }
      c.setLineDash([]);
    }
    for (const t of vis) {
      c.strokeStyle = colorOf(t); c.lineWidth = Math.max(1, sz * 0.35);
      const NB = 8;
      for (let b = 0; b < NB; b++) {
        const s0 = a0 + Math.floor((i - a0) * b / NB), s1 = a0 + Math.floor((i - a0) * (b + 1) / NB);
        c.globalAlpha = 0.12 + 0.75 * (b + 1) / NB;
        c.beginPath(); let pen = false;
        for (let k = s0; k <= s1; k++) {
          const [x, y] = pos(k, t);
          if (!isFinite(x)) { pen = false; continue; }
          const [sx, sy] = toScr(x, y);
          if (pen) c.lineTo(sx, sy); else { c.moveTo(sx, sy); pen = true; }
        }
        c.stroke();
      }
    }
    c.globalAlpha = 1;
  }
  // skeleton
  if (d.skeleton && S.skeleton.length) {
    c.lineWidth = Math.max(1.2, sz * 0.4); c.strokeStyle = "rgba(255,255,255,.7)";
    const bps = S.meta.bodyparts;
    for (let k = 0; k < S.meta.individuals.length; k++) {
      for (const [a, b] of S.skeleton) {
        const ta = k * S.nb + bps.indexOf(a), tb = k * S.nb + bps.indexOf(b);
        if (ta < k * S.nb || tb < k * S.nb || !S.visible.has(ta) || !S.visible.has(tb)) continue;
        if (d.hideLow && raw && (RP(i, ta) < th || RP(i, tb) < th)) continue;
        const [xa, ya] = pos(i, ta), [xb, yb] = pos(i, tb);
        if (!isFinite(xa) || !isFinite(xb)) continue;
        if (S.meta.individuals.length > 1 && d.colorBy === "ind") c.strokeStyle = PALETTE[k % PALETTE.length] + "bb";
        const [sa, sb] = [toScr(xa, ya), toScr(xb, yb)];
        c.beginPath(); c.moveTo(sa[0], sa[1]); c.lineTo(sb[0], sb[1]); c.stroke();
      }
    }
  }
  // points
  for (const t of vis) {
    const col = colorOf(t), p = RP(i, t), st = ST(i, t);
    const low = isFinite(p) && p < th;
    const rx = RX(i, t), ry = RY(i, t), cx = CX(i, t), cy = CY(i, t);
    if (mode === "both" && isFinite(rx)) {        // the original: grey ring, joined to where it went
      const [sx, sy] = toScr(rx, ry);
      if (isFinite(cx) && Math.hypot(cx - rx, cy - ry) * VIEW.s > 2) {
        const [tx, ty] = toScr(cx, cy);
        c.strokeStyle = "rgba(255,255,255,.55)"; c.lineWidth = 1; c.setLineDash([3, 3]);
        c.beginPath(); c.moveTo(sx, sy); c.lineTo(tx, ty); c.stroke(); c.setLineDash([]);
      }
      c.strokeStyle = low ? "rgba(255,120,120,.9)" : "rgba(220,225,230,.9)"; c.lineWidth = 1.5;
      c.beginPath(); c.arc(sx, sy, sz * 0.8 + 1, 0, Math.PI * 2); c.stroke();
    }
    if (raw) {
      if (!isFinite(rx) || (d.hideLow && low)) continue;
      const [sx, sy] = toScr(rx, ry);
      dot(c, sx, sy, sz, col, low);
      if (t === S.sel) selRing(c, sx, sy, sz);
      if (d.names) label(c, sx, sy, sz, S.meta.bodyparts[bpOf(t)]);
      continue;
    }
    if (!isFinite(cx)) {
      if ((st & REMOVED) && isFinite(rx)) {        // removed: a small red cross where the tracker had it
        const [sx, sy] = toScr(rx, ry);
        c.strokeStyle = "#ff5c5c"; c.lineWidth = 1.6; const r = sz * 0.7;
        c.beginPath(); c.moveTo(sx - r, sy - r); c.lineTo(sx + r, sy + r); c.moveTo(sx + r, sy - r); c.lineTo(sx - r, sy + r); c.stroke();
        if (t === S.sel) selRing(c, sx, sy, sz);
      }
      continue;
    }
    const [sx, sy] = toScr(cx, cy);
    if (st & MANUAL) {
      c.fillStyle = col; c.strokeStyle = "#c4b5fd"; c.lineWidth = 2;
      c.beginPath(); c.rect(sx - sz, sy - sz, sz * 2, sz * 2); c.fill(); c.stroke();
    } else {
      dot(c, sx, sy, sz, col, false);
      if (st & INTERP) { c.strokeStyle = "#ffa94d"; c.lineWidth = 2; c.setLineDash([3, 2]); c.beginPath(); c.arc(sx, sy, sz + 3, 0, Math.PI * 2); c.stroke(); c.setLineDash([]); }
    }
    if (t === S.sel) selRing(c, sx, sy, sz);
    if (d.names) label(c, sx, sy, sz, S.meta.bodyparts[bpOf(t)]);
  }
  // new points (centroids)
  const np = S.vars.points.length;
  for (let k = 0; k < np; k++) {
    const x = S.vars.P[(i * np + k) * 2], y = S.vars.P[(i * np + k) * 2 + 1];
    if (!isFinite(x)) continue;
    const [sx, sy] = toScr(x, y), r = sz + 2;
    c.fillStyle = "#fff"; c.strokeStyle = "#111"; c.lineWidth = 1.5;
    c.beginPath(); c.moveTo(sx, sy - r); c.lineTo(sx + r, sy); c.lineTo(sx, sy + r); c.lineTo(sx - r, sy); c.closePath(); c.fill(); c.stroke();
    if (d.names) label(c, sx, sy, sz, S.vars.points[k]);
  }
  // measuring / drawing a zone
  if (S.measuring && S.measuring.a) {
    const [ax, ay] = toScr(...S.measuring.a), [bx, by] = toScr(...(S.measuring.b || S.measuring.hover || S.measuring.a));
    c.strokeStyle = "#ffe066"; c.lineWidth = 2; c.beginPath(); c.moveTo(ax, ay); c.lineTo(bx, by); c.stroke();
    const w = S.measuring.b || S.measuring.hover;
    if (w) { c.fillStyle = "#ffe066"; c.font = "12px sans-serif"; c.fillText(Math.hypot(w[0] - S.measuring.a[0], w[1] - S.measuring.a[1]).toFixed(1) + " px", bx + 8, by - 8); }
  }
  if (S.zoneDraw && S.zoneDraw.a && S.zoneDraw.b) {
    const [ax, ay] = toScr(...S.zoneDraw.a), [bx, by] = toScr(...S.zoneDraw.b);
    c.strokeStyle = "#ffe066"; c.lineWidth = 2; c.setLineDash([5, 4]); c.beginPath();
    if (S.zoneDraw.shape === "circle") c.arc(ax, ay, Math.hypot(bx - ax, by - ay), 0, Math.PI * 2); else c.rect(ax, ay, bx - ax, by - ay);
    c.stroke(); c.setLineDash([]);
  }
}
function dot(c, x, y, r, col, hollow) {
  c.beginPath(); c.arc(x, y, r, 0, Math.PI * 2);
  if (hollow) { c.strokeStyle = col; c.lineWidth = 2; c.stroke(); }
  else { c.fillStyle = col; c.fill(); c.strokeStyle = "rgba(0,0,0,.55)"; c.lineWidth = 1; c.stroke(); }
}
function selRing(c, x, y, r) { c.strokeStyle = "#fff"; c.lineWidth = 1.5; c.beginPath(); c.arc(x, y, r + 5, 0, Math.PI * 2); c.stroke(); }
function label(c, x, y, r, txt) {
  c.font = "11px -apple-system, sans-serif"; c.lineWidth = 3; c.strokeStyle = "rgba(0,0,0,.7)"; c.fillStyle = "#fff";
  c.strokeText(txt, x + r + 3, y - r); c.fillText(txt, x + r + 3, y - r);
}

// ---- mouse on the viewer: select, pan, correct points, measure, draw zones
function nearestPoint(sx, sy, maxd = 14) {
  let best = -1, bd = maxd;
  const raw = S.mode === "raw";
  for (const t of S.visible) {
    let x = ptX(S.frame, t, raw), y = ptY(S.frame, t, raw);
    if (!isFinite(x)) { x = RX(S.frame, t); y = RY(S.frame, t); }
    if (!isFinite(x)) continue;
    const [px, py] = toScr(x, y), dd = Math.hypot(px - sx, py - sy);
    if (dd < bd) { bd = dd; best = t; }
  }
  return best;
}
let drag = null;
VC.addEventListener("pointerdown", (e) => {
  if (!S.meta) return;
  const r = VC.getBoundingClientRect(), sx = e.clientX - r.left, sy = e.clientY - r.top, w = toWorld(sx, sy);
  if (S.measuring) {
    if (!S.measuring.a) S.measuring.a = w; else { S.measuring.b = w; finishMeasure(); }
    drawViewer(); return;
  }
  if (S.zoneDraw) { S.zoneDraw.a = w; S.zoneDraw.b = w; drag = { zone: true }; VC.setPointerCapture(e.pointerId); return; }
  stopPlay();
  const t = nearestPoint(sx, sy);
  if (S.editing && t >= 0) {
    selectTrack(t);
    drag = { t, moved: false }; VC.setPointerCapture(e.pointerId); return;
  }
  if (S.editing && t < 0 && S.sel >= 0 && !isFinite(CX(S.frame, S.sel))) {   // put a missing point where you click
    sendManual([{ row: S.frame, track: S.sel, action: "move", x: w[0], y: w[1] }]);
    return;
  }
  if (t >= 0) selectTrack(t);
  drag = { pan: true, x: e.clientX, y: e.clientY, ox: VIEW.ox, oy: VIEW.oy, moved: false };
  VC.setPointerCapture(e.pointerId);
});
VC.addEventListener("pointermove", (e) => {
  const r = VC.getBoundingClientRect(), sx = e.clientX - r.left, sy = e.clientY - r.top;
  if (S.measuring && S.measuring.a && !S.measuring.b) { S.measuring.hover = toWorld(sx, sy); drawViewer(); return; }
  if (!drag) return;
  if (drag.zone) { S.zoneDraw.b = toWorld(sx, sy); drawViewer(); return; }
  if (drag.pan) {
    if (Math.abs(e.clientX - drag.x) + Math.abs(e.clientY - drag.y) > 3) drag.moved = true;
    VIEW.ox = drag.ox + e.clientX - drag.x; VIEW.oy = drag.oy + e.clientY - drag.y; VIEW.atFit = false;
    $("#viewer").classList.add("panning"); drawViewer(); return;
  }
  const [x, y] = toWorld(sx, sy), k = (S.frame * S.T + drag.t) * 2;
  S.clean[k] = x; S.clean[k + 1] = y; S.st[S.frame * S.T + drag.t] = (S.st[S.frame * S.T + drag.t] & MISSING) | MANUAL;
  drag.moved = true; drag.x = x; drag.y = y; drawViewer();
});
VC.addEventListener("pointerup", () => {
  $("#viewer").classList.remove("panning");
  if (!drag) return;
  const d = drag; drag = null;
  if (d.zone) { finishZone(); return; }
  if (d.t != null && d.moved) sendManual([{ row: S.frame, track: d.t, action: "move", x: d.x, y: d.y }]);
});
VC.addEventListener("wheel", (e) => {
  e.preventDefault(); const r = VC.getBoundingClientRect();
  zoomAt(e.deltaY < 0 ? 1.15 : 1 / 1.15, e.clientX - r.left, e.clientY - r.top);
}, { passive: false });
VC.addEventListener("dblclick", () => { if (!S.editing) { fitView(); drawViewer(); } });

function setMode(m) {
  S.mode = m; $$("#viewMode button").forEach((x) => x.classList.toggle("on", x.dataset.v === m));
  updateViewLabels(); drawAll();
}
$$("#viewMode button").forEach((b) => (b.onclick = () => setMode(b.dataset.v)));
// Always say in words what the viewer and the plots show
function updateViewLabels() {
  if (!S.meta) return;
  const c = S.cmp, nSteps = (S.steps || []).filter((x) => x.on !== false).length, nMan = (S.manual || []).length;
  const names = c ? { clean: c.afterBtn, raw: c.beforeBtn, both: c.bothBtn } : { clean: "Cleaned", raw: "Original", both: "Both" };
  $$("#viewMode button").forEach((b) => (b.textContent = names[b.dataset.v]));
  $("#viewMode").title = c ? `Comparing ${c.head}: ${c.beforeWord} or ${c.afterWord}` : "Original data (as in the file) or cleaned data (after your recipe)";
  const recipe = nSteps || nMan ? `after your recipe (${nSteps} step${nSteps === 1 ? "" : "s"}${nMan ? ` + ${nMan} hand correction${nMan === 1 ? "" : "s"}` : ""})` : "no cleaning yet – same as the original";
  let txt;
  if (c) txt = S.mode === "clean" ? `<b>${esc(c.afterLong)}</b>` : S.mode === "raw" ? `<b>${esc(c.beforeLong)}</b>`
    : `<b>${esc(c.head[0].toUpperCase() + c.head.slice(1))}</b>: <i class="lgd before"></i> ${esc(c.beforeWord)} · <i class="lgd after"></i> ${esc(c.afterWord)}`;
  else txt = S.mode === "clean" ? `<b>Cleaned data</b> · ${recipe}` : S.mode === "raw" ? "<b>Original data</b> · exactly as in the file"
    : `<b>Original + cleaned</b>: <i class="lgd before"></i> original · <i class="lgd after"></i> cleaned`;
  $("#vlabel").innerHTML = txt;
  $("#vlabel").classList.toggle("cmp", !!c);
  $("#plotLegend").innerHTML = `<i class="lg raw"></i>${c ? `<b>${esc(c.beforeWord)}</b>` : "original"}`;
  $("#plotLegend2").innerHTML = `<i class="lg clean"></i>${c ? `<b>${esc(c.afterWord)}</b>` : "cleaned"}`;
  const bar = $("#cmpBar");
  bar.classList.toggle("hidden", !c);
  if (c) {
    const f = c.info || {};
    const bits = [];
    if (f.removed) bits.push(`${f.removed.toLocaleString()} removed`);
    if (f.filled) bits.push(`${f.filled.toLocaleString()} filled`);
    if (f.moved) bits.push(`${f.moved.toLocaleString()} moved, on average ${fmtNum(f.mean_move)} ${S.meta.coord_unit || "px"} (at most ${fmtNum(f.max_move)})`);
    $("#cmpText").innerHTML = `<b>Comparing ${esc(c.head)}</b> – ${f.off ? "switched off: it changes nothing" : bits.length ? bits.join(" · ") : c.same}`;
    $("#cmpMax").classList.toggle("hidden", !f.moved);
    $("#cmpText").title = $("#cmpText").textContent;
  }
  $$(".step").forEach((el) => el.classList.toggle("comparing", !!c && el.dataset.id === c.id));
  $$(".step .scmp").forEach((b) => b.classList.toggle("on", !!c && b.closest(".step").dataset.id === c.id));
  $("#refShow").classList.toggle("on", !!c && c.id === REF_ID);
  $("#refShow").textContent = c && c.id === REF_ID ? "👁 Showing – stop" : "👁 Show original vs your file";
}
// what is compared: one step of the recipe (before / after it), or the original with your own file (REF_ID)
const REF_ID = "__yourfile__";
async function startCompare(id, quiet = false) {
  if (!S.sid) return;
  const isRef = id === REF_ID, k = isRef ? -1 : S.steps.findIndex((x) => x.id === id);
  if (!isRef && k < 0) { stopCompare(); return; }
  if (S.editing) setEditing(false);
  try {
    const b = await apiBin(isRef ? `/api/reference/${S.sid}` : `/api/compare/${S.sid}?` + qs({ step: id }));
    const nT = S.n * S.T, wasCmp = !!S.cmp, sameKind = wasCmp && S.cmp.id === id;
    const words = isRef
      ? { head: `the original with your file (${(S.reference && S.reference.name) || "your file"})`, beforeWord: "original", afterWord: "your file",
        beforeLong: "Original data · exactly as in the file", afterLong: `Your file · ${(S.reference && S.reference.name) || ""}`,
        beforeBtn: "Original", afterBtn: "Your file", bothBtn: "Both", same: "your file has the same positions as the original" }
      : { head: `step ${k + 1} · ${STEP_UI[S.steps[k].type].title}`, beforeWord: `before step ${k + 1}`, afterWord: `after step ${k + 1}`,
        beforeLong: `Before step ${k + 1} · ${STEP_UI[S.steps[k].type].title}`, afterLong: `After step ${k + 1} · ${STEP_UI[S.steps[k].type].title}`,
        beforeBtn: "Before", afterBtn: "After", bothBtn: "Before + after", same: "it changes nothing in this data" };
    S.cmp = { id, k, ...words, info: JSON.parse(b.headers.get("X-Compare") || "{}"),
      before: new Float32Array(b.buf, 0, nT * 3), after: new Float32Array(b.buf, nT * 12, nT * 2), st: new Uint8Array(b.buf, nT * 20, nT) };
    S.speedCache = null;
    if (!wasCmp) S.modeBeforeCmp = S.mode;
    if (!wasCmp && S.mode !== "both") setMode("both"); else { updateViewLabels(); drawAll(); }
    if (!quiet && !sameKind) toast(isRef ? "Grey = the original, colour = your file – in the video and the plots."
      : `Comparing step ${k + 1}: grey = before it, colour = after it. Change its settings and watch.`, false, 5000);
  } catch (e) { toast(e.message, true); }
}
function stopCompare() {
  if (!S.cmp) return;
  S.cmp = null; S.speedCache = null;
  if (S.modeBeforeCmp) { const m = S.modeBeforeCmp; S.modeBeforeCmp = null; setMode(m); return; }
  updateViewLabels(); drawAll();
}
function gotoBiggest(info) {
  if (!info || info.max_frame == null) return;
  stopPlay();
  if (info.max_track !== S.sel) selectTrack(info.max_track);
  if (!S.visible.has(info.max_track)) { S.visible.add(info.max_track); renderPoints(); }
  zoomPlotTo(Math.max(0, info.max_frame - 30), Math.min(S.n - 1, info.max_frame + 30));
  setFrame(info.max_frame, true); drawPlots();
}
$("#cmpStop").onclick = () => { S.cmpWant = null; stopCompare(); };
$("#cmpMax").onclick = () => gotoBiggest(S.cmp && S.cmp.info);
function setEditing(on) {
  if (on && S.cmp) stopCompare();
  S.editing = on; $("#btnEdit").classList.toggle("on", on); $("#viewer").classList.toggle("editing", on);
  if (on && S.mode === "raw") setMode("clean");
  hint(on ? "Correcting: drag a point · click where a missing point should be (selected point) · Delete = remove · R = restore · E = stop" : "");
}
$("#btnEdit").onclick = () => setEditing(!S.editing);
function hint(t) { $("#vhint").textContent = t; $("#vhint").classList.toggle("hidden", !t); }

async function sendManual(add, extra = {}) {
  try {
    const d = await api(`/api/manual/${S.sid}`, { add, ...extra });
    applyReports(d); S.manual = d.manual;
    await fetchClean(); await fetchVars();
    renderManual(); renderStepResults(); updateViewLabels(); drawAll();
  } catch (e) { toast(e.message, true); }
}
function manualKey(action) {
  if (!S.editing || S.sel < 0) return;
  sendManual([{ row: S.frame, track: S.sel, action }]);
  toast(action === "delete" ? `${esc(S.tracks[S.sel])} removed in frame ${vframe(S.frame)}` : `${esc(S.tracks[S.sel])} back to its original position`);
}

// ---- measuring a known length → pixels per cm
function startMeasure() {
  if (!S.meta.video) { toast("Measuring needs the video."); }
  S.measuring = {}; hint("Click both ends of something whose real length you know (Esc to stop)");
  tabTo("vars");
}
$("#btnMeasure2").onclick = startMeasure;
function finishMeasure() {
  const m = S.measuring; S.measuring = null; hint("");
  const px = Math.hypot(m.b[0] - m.a[0], m.b[1] - m.a[1]);
  const unit = $("#cUnit").value;
  const v = prompt(`The line is ${px.toFixed(1)} px long. How long is it in reality (${unit})?`);
  const real = parseFloat((v || "").replace(",", "."));
  if (real > 0) { $("#cScale").value = +(px / real).toFixed(4); saveCalib(); toast(`Scale: ${(px / real).toFixed(2)} px = 1 ${unit}`); }
  drawViewer();
}
function startZone(varId, shape) {
  S.zoneDraw = { varId, shape }; hint(shape === "circle" ? "Drag from the centre outwards" : "Drag a rectangle (Esc to stop)");
}
function finishZone() {
  const z = S.zoneDraw; S.zoneDraw = null; hint("");
  const d = S.varDefs.find((v) => v.id === z.varId); if (!d || !z.a || !z.b) return;
  const p = d.params;
  if (z.shape === "circle") Object.assign(p, { shape: "circle", cx: +z.a[0].toFixed(1), cy: +z.a[1].toFixed(1), r: +Math.hypot(z.b[0] - z.a[0], z.b[1] - z.a[1]).toFixed(1) });
  else Object.assign(p, { shape: "rect", x0: +Math.min(z.a[0], z.b[0]).toFixed(1), y0: +Math.min(z.a[1], z.b[1]).toFixed(1), x1: +Math.max(z.a[0], z.b[0]).toFixed(1), y1: +Math.max(z.a[1], z.b[1]).toFixed(1) });
  renderVars(); saveVars();
}

// ============================================================================ playing
$("#btnPlay").onclick = () => (S.playing ? stopPlay() : startPlay());
function startPlay() {
  if (S.frame >= S.n - 1) setFrame(0);
  S.playing = true; $("#btnPlay").textContent = "❚❚";
  const t0 = performance.now(), f0 = S.frame, sp = +$("#speed").value, rate = (fps() || 30) * sp;
  const stride = Math.max(1, Math.round(rate / 40));       // fast playing: show every k-th frame
  const loop = () => {
    if (!S.playing) return;
    let want = f0 + Math.floor((performance.now() - t0) / 1000 * rate);
    want -= (want - f0) % stride;
    if (want >= S.n - 1) { setFrame(S.n - 1); stopPlay(); return; }
    if (S.meta.video) {
      for (let k = 0, j = want; k < 8 && j < S.n; k++, j += stride) if (S.inflight.size < 6) loadFrame(j);
      // show the newest frame that is ready (never go back)
      let show = -1;
      for (let j = want; j > S.frame; j -= stride) if (cachedFrame(j)) { show = j; break; }
      if (show > S.frame) setFrame(show);
    } else if (want !== S.frame) setFrame(want);
    S.raf = requestAnimationFrame(loop);
  };
  S.raf = requestAnimationFrame(loop);
}
function stopPlay() {
  S.playing = false; cancelAnimationFrame(S.raf); $("#btnPlay").textContent = "▶";
  if (S.meta) drawPlots();
}
$("#speed").onchange = () => { if (S.playing) { stopPlay(); startPlay(); } };
$("#bM1").onclick = () => setFrame(S.frame - 1);
$("#bP1").onclick = () => setFrame(S.frame + 1);
$("#bM10").onclick = () => setFrame(S.frame - 10);
$("#bP10").onclick = () => setFrame(S.frame + 10);
$("#frameNum").onkeydown = (e) => {
  if (e.key !== "Enter") return;
  const v = +e.target.value; let i = v;
  if (S.meta.frames) { i = S.meta.frames.findIndex((f) => f >= v); if (i < 0) i = S.n - 1; }
  setFrame(i); e.target.blur();
};

// ============================================================================ timeline (problems + position)
const TL = $("#tlcanvas"), tctx = TL.getContext("2d");
function drawTimeline() {
  if (!S.meta) return;
  const W = TL.width, H = TL.height, c = tctx, n = S.n;
  c.clearRect(0, 0, W, H);
  c.fillStyle = "#fbfcfc"; c.fillRect(0, 0, W, H);
  const pf = S.quality && S.quality.pf;
  if (pf) {                                          // problems in the original data (all points)
    const maxv = Math.max(1, Math.min(S.T, 6));
    for (let x = 0; x < W; x++) {
      const a = Math.floor(x * n / W), b = Math.max(a + 1, Math.floor((x + 1) * n / W));
      let m = 0; for (let i = a; i < b; i++) if (pf[i] > m) m = pf[i];
      if (m) { c.fillStyle = `rgba(224,72,72,${0.18 + 0.82 * Math.min(1, m / maxv)})`; c.fillRect(x, 0, 1, H * 0.62); }
    }
  }
  if (S.st) {                                        // what cleaning did to the selected point
    const t = S.sel, y = H * 0.68, h = H * 0.32;
    for (let x = 0; x < W; x++) {
      const a = Math.floor(x * n / W), b = Math.max(a + 1, Math.floor((x + 1) * n / W));
      let any = 0, nan = false;
      for (let i = a; i < b; i++) { const s = S.st[i * S.T + t]; any |= s; if (!isFinite(CX(i, t))) nan = true; }
      const col = (any & MANUAL) ? "#8b5cf6" : nan ? "#9aa4aa" : (any & INTERP) ? "#f0962a" : (any & REMOVED) ? "#e04848" : null;
      if (col) { c.fillStyle = col; c.fillRect(x, y, 1, h); }
    }
  }
  if (S.plotRange) {
    const [a, b] = S.plotRange;
    c.fillStyle = "rgba(18,138,134,.10)"; c.fillRect(a / n * W, 0, Math.max(2, (b - a) / n * W), H);
  }
  const x = (S.frame + 0.5) / n * W;
  c.fillStyle = "#128a86"; c.fillRect(x - 1 * DPR, 0, 2 * DPR, H);
}
(() => {
  let down = false;
  const go = (e) => { const r = TL.getBoundingClientRect(); setFrame((e.clientX - r.left) / r.width * S.n); };
  TL.addEventListener("pointerdown", (e) => { if (!S.meta) return; stopPlay(); down = true; TL.setPointerCapture(e.pointerId); go(e); });
  TL.addEventListener("pointermove", (e) => { if (down) go(e); });
  TL.addEventListener("pointerup", () => { down = false; drawPlots(); });
})();

// ============================================================================ plots
const PC = $("#pcanvas"), pctx = PC.getContext("2d"), PK = $("#pcursor"), kctx = PK.getContext("2d");
const PADL = 58, PADR = 10;
function speedSeries() {
  if (S.speedCache && S.speedCache.t === S.sel) return S.speedCache;
  const t = S.sel, n = S.n, raw = new Float32Array(n), cl = new Float32Array(n);
  raw[0] = cl[0] = NaN;
  for (let i = 1; i < n; i++) {
    raw[i] = Math.hypot(RX(i, t) - RX(i - 1, t), RY(i, t) - RY(i - 1, t));
    cl[i] = Math.hypot(CX(i, t) - CX(i - 1, t), CY(i, t) - CY(i - 1, t));
  }
  S.speedCache = { t, raw, cl };
  return S.speedCache;
}
function plotRows() {
  const t = S.sel, rows = [];
  if (!S.meta) return rows;
  const ax = S.meta.plane || "xy", u = S.meta.coord_unit || "px";
  if (S.plotRows.x) rows.push({ name: ax[0], unit: u, raw: (i) => RX(i, t), cl: (i) => CX(i, t), status: true });
  if (S.plotRows.y) rows.push({ name: ax[1], unit: u, raw: (i) => RY(i, t), cl: (i) => CY(i, t), status: true, invert: true });
  if (S.plotRows.p && S.meta.has_likelihood) rows.push({ name: "likelihood", unit: "", raw: (i) => RP(i, t), cl: null, fixed: [0, 1], thr: thr() });
  if (S.plotRows.v) { const sp = speedSeries(); rows.push({ name: "speed", unit: `${u}/frame`, raw: (i) => sp.raw[i], cl: (i) => sp.cl[i], status: true }); }
  const nv = S.vars.ids.length;
  S.varDefs.forEach((d) => {
    const k = S.vars.ids.indexOf(d.id);
    if (!d.plot || k < 0) return;
    const inf = S.varInfo.find((v) => v.id === d.id) || {};
    rows.push({ name: d.name, unit: inf.units || "", raw: null, cl: (i) => S.vars.V[i * nv + k], var: true, step: d.type === "zone" });
  });
  return rows;
}
function rowGeom(rows) {
  const H = PC.height / DPR, gap = 6, h = rows.length ? (H - 14 - gap * (rows.length - 1)) / rows.length : 0;
  return rows.map((r, k) => ({ y0: k * (h + gap), h }));
}
function drawPlots() {
  if (!S.meta) return;
  const c = pctx, W = PC.width / DPR, H = PC.height / DPR;
  c.setTransform(DPR, 0, 0, DPR, 0, 0); c.clearRect(0, 0, W, H);
  if (!S.plotRange) S.plotRange = [0, S.n - 1];
  const [a, b] = S.plotRange, span = Math.max(1, b - a), pw = W - PADL - PADR;
  const X = (i) => PADL + (i - a) / span * pw;
  const rows = plotRows(), G = rowGeom(rows);
  $("#plotWhat").textContent = S.tracks[S.sel] ? `· ${S.tracks[S.sel]}` : "";
  const t = S.sel, dense = span > pw * 1.5;
  rows.forEach((r, k) => {
    const { y0, h } = G[k];
    // y range over the visible frames
    let lo = Infinity, hi = -Infinity;
    if (r.fixed) [lo, hi] = r.fixed;
    else {
      const stp = Math.max(1, Math.floor(span / 4000));
      for (let i = Math.floor(a); i <= b; i += stp) {
        for (const f of [r.raw, r.cl]) { if (!f) continue; const v = f(i); if (isFinite(v)) { if (v < lo) lo = v; if (v > hi) hi = v; } }
      }
      if (!isFinite(lo)) { lo = 0; hi = 1; }
      if (r.name === "speed" || r.var) {           // a few huge jumps shouldn't squash the plot: clip at a robust maximum
        const vals = []; for (let i = Math.floor(a); i <= b; i += Math.max(1, Math.floor(span / 3000))) { const v = r.cl(i); if (isFinite(v)) vals.push(v); }
        vals.sort((p, q) => p - q);
        if (vals.length > 20 && !r.step) { const q = vals[Math.floor(vals.length * 0.995)]; const q0 = vals[Math.floor(vals.length * 0.005)]; if (q > q0) { hi = Math.min(hi, q * 1.15); lo = Math.max(lo, q0 < 0 ? q0 * 1.15 : lo); } }
      }
      const pad = (hi - lo) * 0.08 || 1; lo -= pad; hi += pad;
    }
    const Y = (v) => r.invert ? y0 + (v - lo) / (hi - lo) * h : y0 + h - (v - lo) / (hi - lo) * h;
    c.fillStyle = "#fafcfc"; c.fillRect(PADL, y0, pw, h);
    c.strokeStyle = "#edf1f1"; c.lineWidth = 1; c.strokeRect(PADL + 0.5, y0 + 0.5, pw - 1, h - 1);
    // labels
    c.fillStyle = "#66727a"; c.font = "11px -apple-system, sans-serif"; c.textAlign = "right";
    c.fillText(r.name.length > 10 ? r.name.slice(0, 9) + "…" : r.name, PADL - 6, y0 + 11);
    c.fillStyle = "#9aa4aa"; c.font = "10px -apple-system, sans-serif";
    if (r.unit && h > 52) c.fillText(r.unit, PADL - 6, y0 + 23);
    if (h > 34) { c.fillText(fmtNum(r.invert ? lo : hi), PADL - 6, y0 + (h > 52 ? 35 : 23)); c.fillText(fmtNum(r.invert ? hi : lo), PADL - 6, y0 + h - 2); }
    c.textAlign = "left";
    if (r.thr != null) { c.strokeStyle = "rgba(224,72,72,.45)"; c.setLineDash([4, 3]); c.beginPath(); c.moveTo(PADL, Y(r.thr)); c.lineTo(PADL + pw, Y(r.thr)); c.stroke(); c.setLineDash([]); }
    c.save(); c.beginPath(); c.rect(PADL, y0, pw, h); c.clip();
    if (r.raw) series(c, r.raw, a, b, X, Y, pw, r.cl ? "#bcc4ca" : "#128a86", r.cl ? 1 : 1.3);
    if (r.cl) series(c, r.cl, a, b, X, Y, pw, r.var ? "#5b4bd6" : "#128a86", 1.4);
    if (r.status) {                                  // removed / interpolated / corrected
      if (!dense) {
        for (let i = Math.floor(a); i <= b; i++) {
          const s = ST(i, t);
          if (!(s & (REMOVED | INTERP | MANUAL))) continue;
          if (s & MANUAL) { const v = r.cl(i); if (isFinite(v)) { c.fillStyle = "#8b5cf6"; c.fillRect(X(i) - 3, Y(v) - 3, 6, 6); } }
          else if ((s & INTERP) && isFinite(r.cl(i))) { c.fillStyle = "#f0962a"; c.beginPath(); c.arc(X(i), Y(r.cl(i)), 2.6, 0, 7); c.fill(); }
          else if ((s & REMOVED) && r.raw && isFinite(r.raw(i))) { c.fillStyle = "#e04848"; c.beginPath(); c.arc(X(i), Y(r.raw(i)), 2.6, 0, 7); c.fill(); }
        }
      } else {
        for (let x = 0; x < pw; x++) {
          const i0 = Math.floor(a + x / pw * span), i1 = Math.max(i0 + 1, Math.floor(a + (x + 1) / pw * span));
          let any = 0; for (let i = i0; i < i1 && i < S.n; i++) any |= ST(i, t);
          const col = (any & MANUAL) ? "#8b5cf6" : (any & INTERP) ? "#f0962a" : (any & REMOVED) ? "#e04848" : null;
          if (col) { c.fillStyle = col; c.fillRect(PADL + x, y0 + h - 3, 1, 3); }
        }
      }
    }
    c.restore();
  });
  // frame axis
  c.fillStyle = "#9aa4aa"; c.font = "10px -apple-system, sans-serif";
  const ts = niceStep(span / 8);
  for (let f = Math.ceil(a / ts) * ts; f <= b; f += ts) {
    c.fillText(fps() ? fmtClock(vframe(f) / fps()) : String(vframe(f)), X(f) - 10, H - 2);
  }
  if (!rows.length) { c.fillStyle = "#9aa4aa"; c.font = "12px sans-serif"; c.fillText("Tick x, y, likelihood or speed above – or ‘plot’ a variable.", PADL, 30); }
  S.plotGeom = { rows, G, X, a, b, pw };
  drawCursor();
}
function series(c, f, a, b, X, Y, pw, color, lw) {
  c.strokeStyle = color; c.lineWidth = lw;
  const span = b - a;
  c.beginPath();
  if (span <= pw * 1.5) {
    let pen = false;
    for (let i = Math.max(0, Math.floor(a) - 1); i <= Math.min(S.n - 1, Math.ceil(b) + 1); i++) {
      const v = f(i);
      if (!isFinite(v)) { pen = false; continue; }
      if (pen) c.lineTo(X(i), Y(v)); else { c.moveTo(X(i), Y(v)); pen = true; }
    }
  } else {                                           // many frames per pixel: draw min–max of each pixel column
    let pen = false;
    for (let x = 0; x < pw; x++) {
      const i0 = Math.floor(a + x / pw * span), i1 = Math.min(S.n, Math.max(i0 + 1, Math.floor(a + (x + 1) / pw * span)));
      let lo = Infinity, hi = -Infinity;
      for (let i = i0; i < i1; i++) { const v = f(i); if (v < lo) lo = v; if (v > hi) hi = v; }
      if (!isFinite(lo)) { pen = false; continue; }
      const px = 58 + x + 0.5;
      if (pen) c.lineTo(px, Y(lo)); else c.moveTo(px, Y(lo));
      c.lineTo(px, Y(hi)); pen = true;
    }
  }
  c.stroke();
}
function drawCursor(hoverX) {
  const c = kctx, W = PK.width / DPR, H = PK.height / DPR;
  c.setTransform(DPR, 0, 0, DPR, 0, 0); c.clearRect(0, 0, W, H);
  const g = S.plotGeom; if (!g) return;
  const x = g.X(S.frame);
  if (x >= PADL && x <= W - PADR) { c.fillStyle = "rgba(18,138,134,.9)"; c.fillRect(x - 0.75, 0, 1.5, H - 12); }
  if (hoverX != null) {
    const i = Math.round(g.a + (hoverX - PADL) / g.pw * (g.b - g.a));
    if (i < 0 || i >= S.n) return;
    c.strokeStyle = "rgba(0,0,0,.25)"; c.beginPath(); c.moveTo(hoverX, 0); c.lineTo(hoverX, H - 12); c.stroke();
    c.font = "11px -apple-system, sans-serif";
    g.rows.forEach((r, k) => {
      const v = r.cl ? r.cl(i) : r.raw(i), v0 = r.raw && r.cl ? r.raw(i) : null;
      const txt = `${fmtNum(v, 4)}${v0 != null && isFinite(v0) && Math.abs(v0 - v) > 0.05 ? ` (orig. ${fmtNum(v0, 4)})` : ""}`;
      const tw = c.measureText(txt).width;
      const lx = hoverX + 8 + tw > W ? hoverX - tw - 8 : hoverX + 8;
      c.fillStyle = "rgba(255,255,255,.9)"; c.fillRect(lx - 3, g.G[k].y0 + 2, tw + 6, 15);
      c.fillStyle = "#1b2428"; c.fillText(txt, lx, g.G[k].y0 + 13);
    });
    c.fillStyle = "#66727a"; c.fillText(`frame ${vframe(i)}`, Math.min(hoverX + 8, W - 70), H - 14);
  }
}
(() => {
  let d = null;
  const fx = (e) => { const r = PK.getBoundingClientRect(); return e.clientX - r.left; };
  PK.addEventListener("pointerdown", (e) => { if (!S.meta) return; stopPlay(); d = { x: fx(e), r: [...S.plotRange], moved: false }; PK.setPointerCapture(e.pointerId); });
  PK.addEventListener("pointermove", (e) => {
    const x = fx(e);
    if (!d) { drawCursor(x); return; }
    const g = S.plotGeom, dx = x - d.x;
    if (Math.abs(dx) > 3) d.moved = true;
    if (d.moved) {
      const span = d.r[1] - d.r[0], sh = -dx / g.pw * span;
      let a0 = clamp(d.r[0] + sh, 0, S.n - 1 - span);
      S.plotRange = [a0, a0 + span]; drawPlots(); drawTimeline();
    }
  });
  PK.addEventListener("pointerup", (e) => {
    if (d && !d.moved) { const g = S.plotGeom; setFrame(g.a + (fx(e) - PADL) / g.pw * (g.b - g.a)); }
    d = null;
  });
  PK.addEventListener("pointerleave", () => drawCursor());
  PK.addEventListener("wheel", (e) => {
    e.preventDefault();
    const g = S.plotGeom; if (!g) return;
    const x = fx(e), at = g.a + (x - PADL) / g.pw * (g.b - g.a);
    const f = e.deltaY < 0 ? 1 / 1.25 : 1.25;
    let span = clamp((g.b - g.a) * f, 20, S.n - 1);
    let a0 = clamp(at - (at - g.a) * span / (g.b - g.a), 0, S.n - 1 - span);
    S.plotRange = [a0, a0 + span]; drawPlots(); drawTimeline();
  }, { passive: false });
  PK.addEventListener("dblclick", () => { S.plotRange = [0, S.n - 1]; drawPlots(); drawTimeline(); });
})();
$("#plotFit").onclick = () => { S.plotRange = [0, S.n - 1]; drawPlots(); drawTimeline(); };
$$(".prow").forEach((cb) => (cb.onchange = () => { S.plotRows[cb.dataset.row] = cb.checked; drawPlots(); }));
(() => {   // resize the plot panel
  let d = null; const el = $("#plotResize");
  el.addEventListener("pointerdown", (e) => { d = { y: e.clientY, h: $("#plots").offsetHeight }; el.setPointerCapture(e.pointerId); });
  el.addEventListener("pointermove", (e) => { if (!d) return; $("#plots").style.height = clamp(d.h - (e.clientY - d.y), 120, window.innerHeight * 0.7) + "px"; resizeAll(); drawAll(); });
  el.addEventListener("pointerup", () => { d = null; try { localStorage.setItem("trackkit.plotH", $("#plots").style.height); } catch (_) { /* */ } });
})();
function zoomPlotTo(i0, i1) {
  const span = Math.max(60, (i1 - i0) * 4), mid = (i0 + i1) / 2;
  const a0 = clamp(mid - span / 2, 0, Math.max(0, S.n - 1 - span));
  S.plotRange = [a0, Math.min(S.n - 1, a0 + span)];
}

// ============================================================================ ① check
async function runCheck() {
  if (!S.sid) return;
  const which = $("#checkWhich .on").dataset.w;
  try {
    const j = $("#jumpN").value;
    const q = await api(`/api/check/${S.sid}`, { threshold: thr(), jump: j ? +j : null, which });
    const bin = atob(q.perframe), pf = new Uint8Array(bin.length);
    for (let i = 0; i < bin.length; i++) pf[i] = bin.charCodeAt(i);
    q.pf = pf; S.quality = q; S.events = q.events;
    renderDiagnosis(); renderQuality(); renderEvents(); renderPoints(); drawTimeline(); updateProbHere();
  } catch (e) { toast(e.message, true); }
}
const runCheckSoon = debounce(runCheck, 350);
function renderQuality() {
  const q = S.quality, m = S.meta;
  const sc = q.score, word = sc > 0.95 ? "very good" : sc > 0.85 ? "good" : sc > 0.7 ? "fair – worth cleaning" : "poor – check carefully";
  const which = $("#checkWhich .on").dataset.w === "clean" ? "cleaned" : "original";
  $("#qualScore").innerHTML = `<b class="big">${Math.round(sc * 100)}</b> / 100 · ${word} <span class="small muted">(${which} data · ${q.n_events.toLocaleString()} problems)</span>
    <span class="info" data-help="score">i</span>`;
  const cell = (v, bad, good, fmt) => {
    const col = v <= good ? "#e2f5ea" : v >= bad ? "#fde5e5" : "#fff1d9";
    return `<span class="cellbar" style="background:${col}">${fmt(v)}</span>`;
  };
  $("#qTable").innerHTML = `<table><thead><tr><th>point</th>${m.has_likelihood ? "<th title='mean likelihood'>mean p</th><th title='likelihood below the threshold'>unsure</th>" : ""}
    <th title="no position">missing</th><th title="sudden jumps">jumps</th><th title="longest stretch of missing / unsure frames">longest gap</th></tr></thead><tbody>` +
    q.tracks.map((r, t) => `<tr data-t="${t}" class="${t === S.sel ? "sel" : ""}"><td><span class="dot" style="display:inline-block;width:8px;height:8px;border-radius:50%;background:${colorOf(t)}"></span> ${esc(r.track)}</td>
      ${m.has_likelihood ? `<td>${r.mean_p == null ? "–" : r.mean_p.toFixed(2)}</td><td>${cell(r.low, 0.1, 0.02, (v) => pct(v))}</td>` : ""}
      <td>${cell(r.missing, 0.1, 0.02, (v) => pct(v))}</td><td title="threshold ${r.jump_thr ? r.jump_thr.toFixed(1) + " px/frame" : "–"}">${cell(r.jumps, 20, 2, (v) => v)}</td>
      <td>${cell(r.longest_gap, (fps() || 30) * 1, (fps() || 30) / 5, (v) => r.longest_gap_s != null ? r.longest_gap_s.toFixed(2) + " s" : v + " fr")}</td></tr>`).join("") +
    "</tbody></table>";
  $$("#qTable tr[data-t]").forEach((tr) => (tr.onclick = () => selectTrack(+tr.dataset.t)));
}
// ---- what TrackKit found, in plain words, and what to do about it
const LEVEL = { bad: ["⛔", "Serious"], warn: ["⚠", "Worth fixing"], info: ["ℹ", "Good to know"], ok: ["✓", "OK"] };
function renderDiagnosis() {
  const g = S.quality && S.quality.diagnosis, el = $("#diag");
  if (!g) { el.innerHTML = ""; return; }
  const F = g.findings;
  el.innerHTML = `<div class="dverdict lv-${g.level}"><span class="dic">${LEVEL[g.level][0]}</span><div><b>${esc(g.verdict)}</b>
      <div class="small muted">Found in the original data. Each point below says why it matters and what to do.</div></div></div>` +
    (F.length ? F.map((f, k) => `<div class="dfind lv-${f.level}${f.done ? " done" : ""}" data-k="${k}">
      <div class="dt"><span class="dic">${f.done ? "✓" : LEVEL[f.level][0]}</span><b>${esc(f.title)}</b></div>
      <div class="dd">${esc(f.detail)}</div>
      ${f.why ? `<div class="dw">${esc(f.why)}</div>` : ""}
      <div class="da">${f.frame != null ? `<button class="small dshow">▶ Show me (frame ${vframe(f.frame)})</button>` : ""}
        ${f.fix ? (f.done ? `<span class="small ok">✓ Your recipe has this step – compare it in ② Clean</span>`
          : `<button class="small primary dfix">＋ ${esc(f.fix.label.replace(/^Add: /, ""))}</button>`) : ""}</div></div>`).join("")
      : `<p class="small muted">No problems found.</p>`);
  el.querySelectorAll(".dfind").forEach((card) => {
    const f = F[+card.dataset.k];
    const sh = card.querySelector(".dshow");
    if (sh) sh.onclick = () => {
      stopPlay();
      const t = f.tracks && f.tracks.length ? S.tracks.indexOf(f.tracks[0]) : -1;
      if (t >= 0) { selectTrack(t); if (!S.visible.has(t)) { S.visible.add(t); renderPoints(); } }
      zoomPlotTo(Math.max(0, f.frame - 40), Math.min(S.n - 1, f.frame + 40));
      setFrame(f.frame, true); drawPlots(); drawTimeline();
    };
    const fx = card.querySelector(".dfix");
    if (fx) fx.onclick = () => addFix(f);
  });
}
const STEP_RANK = ["swap", "likelihood", "bounds", "jumps", "speed", "skeleton", "interpolate", "kalman", "smooth"];
async function addFix(f) {
  let first = null;
  for (const x of f.fix.steps) {
    if (x.type !== "swap" && S.steps.some((y) => y.type === x.type)) continue;     // already there: keep yours
    const st = { id: uid(), type: x.type, on: true, tracks: "all", params: { ...(S.sys.step_defaults[x.type] || {}), ...x.params } };
    let at = S.steps.findIndex((y) => STEP_RANK.indexOf(y.type) > STEP_RANK.indexOf(x.type)); if (at < 0) at = S.steps.length;
    S.steps.splice(at, 0, st); if (!first) first = st;
  }
  if (!first) { toast("Your recipe already has these steps."); return; }
  S.cmpWant = first.id;
  renderSteps(); tabTo("clean"); await saveSteps();
  const el = $(`.step[data-id="${first.id}"]`); if (el) el.scrollIntoView({ block: "nearest", behavior: "smooth" });
  runCheckSoon();
  toast(`Added to the recipe (step ${S.steps.indexOf(first) + 1}). Grey = before it, colour = after it – change its settings and watch.`, false, 6000);
}
function filteredEvents() {
  const ty = $("#evType").value, sel = $("#evSel").checked;
  return S.events.filter((e) => (!ty || e.type === ty) && (!sel || e.track === S.sel || e.track2 === S.sel));
}
function renderEvents() {
  const ev = filteredEvents(), lim = S.evLimit || 300;
  $("#evCount").textContent = ` ${ev.length.toLocaleString()}${S.quality && S.quality.n_events > S.events.length ? " (first 20 000)" : ""}`;
  $("#evList").innerHTML = ev.slice(0, lim).map((e, k) => `<div class="ev" data-k="${k}"><span class="f">${vframe(e.start)}${e.end > e.start ? "–" + vframe(e.end) : ""}</span>
      <span><i class="k ${e.type}"></i><b>${esc(S.tracks[e.track])}</b> ${esc(e.text)}</span></div>`).join("") +
    (ev.length > lim ? `<p><button class="linklike small" id="evMore">show more</button></p>` : "") +
    (!ev.length ? '<p class="small muted">No problems of this kind. 🎉</p>' : "");
  $$("#evList .ev").forEach((el) => (el.onclick = () => gotoEvent(ev[+el.dataset.k])));
  const more = $("#evMore"); if (more) more.onclick = () => { S.evLimit = lim + 500; renderEvents(); };
}
function gotoEvent(e) {
  stopPlay();
  if (e.track !== S.sel) selectTrack(e.track);
  if (!S.visible.has(e.track)) { S.visible.add(e.track); renderPoints(); }
  zoomPlotTo(e.start, e.end);
  setFrame(e.start, true); drawPlots(); drawTimeline();
}
function updateProbHere() {
  if (!S.events) return;
  const here = S.events.filter((e) => e.start <= S.frame && e.end >= S.frame);
  $("#probHere").textContent = $("#probHere").title = here.length ? `⚠ ${here.length} problem${here.length > 1 ? "s" : ""} here: ${[...new Set(here.map((e) => S.tracks[e.track]))].slice(0, 3).join(", ")}` : "";
}
function nextProblem(dir) {
  const ev = filteredEvents(); if (!ev.length) return;
  const e = dir > 0 ? ev.find((x) => x.start > S.frame) : [...ev].reverse().find((x) => x.start < S.frame);
  if (e) gotoEvent(e); else toast(dir > 0 ? "No more problems after this frame." : "No problems before this frame.");
}
$("#bNextProb").onclick = () => nextProblem(1);
$("#bPrevProb").onclick = () => nextProblem(-1);
$("#evType").onchange = renderEvents; $("#evSel").onchange = renderEvents;
$$("#checkWhich button").forEach((b) => (b.onclick = () => { $$("#checkWhich button").forEach((x) => x.classList.toggle("on", x === b)); runCheck(); }));
function syncThr(v) {
  S.settings.likelihood_threshold = +v; $("#thr").value = v; $("#thrN").value = v;
  api("/api/settings", { likelihood_threshold: +v }).catch(() => {});
  runCheckSoon(); drawAll();
}
$("#thr").oninput = (e) => syncThr(e.target.value);
$("#thrN").onchange = (e) => syncThr(clamp(+e.target.value, 0, 1));
$("#jumpN").onchange = runCheck;
$("#btnSuggest").onclick = async () => {
  if (S.steps.length && !confirm("Replace your current cleaning recipe with the suggested one?")) return;
  const d = await api(`/api/suggest/${S.sid}`, { threshold: thr() });
  stopCompare(); S.steps = d.steps; renderSteps(); await saveSteps(); tabTo("clean");
  toast("✨ A starting recipe was made from the check. Look at each step – everything can be changed.", false, 6000);
};

// ============================================================================ ② clean (the recipe)
const STEP_UI = {
  likelihood: { title: "Likelihood filter", verb: "removed", needsP: true,
    params: [{ k: "threshold", l: "Below", type: "range", min: 0, max: 1, step: 0.01 }] },
  bounds: { title: "Outside the frame", verb: "removed",
    params: [{ k: "use_video", l: "Use", type: "check", text: "the video frame" },
      { k: "x0", l: "x from", type: "num", unit: "px", hideIf: "use_video" }, { k: "x1", l: "x to", type: "num", unit: "px", hideIf: "use_video" },
      { k: "y0", l: "y from", type: "num", unit: "px", hideIf: "use_video" }, { k: "y1", l: "y to", type: "num", unit: "px", hideIf: "use_video" }] },
  jumps: { title: "Jump filter", verb: "removed",
    params: [{ k: "max_dist", l: "Max distance", type: "num", unit: "px", step: 1, help: "jumpdist" },
      { k: "window", l: "Median window", type: "num", unit: "frames", min: 3, step: 2 }] },
  speed: { title: "Speed limit", verb: "removed",
    params: [{ k: "max_speed", l: "Max speed", type: "num", unit: "px / frame", step: 1 },
      { k: "reset_after", l: "Check gaps up to", type: "num", unit: "frames", min: 1 }] },
  skeleton: { title: "Skeleton check", verb: "removed",
    params: [{ k: "k", l: "Tolerance", type: "num", unit: "× spread (MAD)", step: 0.5 }, { k: "min_tol", l: "At least", type: "num", unit: "px", step: 1 }] },
  interpolate: { title: "Interpolation", verb: "filled",
    params: [{ k: "method", l: "Method", type: "select", opts: [["linear", "linear (straight line)"], ["pchip", "pchip (smooth, no overshoot)"], ["cubic", "cubic spline"], ["nearest", "nearest value"]] },
      { k: "max_gap", l: "Fill gaps up to", type: "num", unit: "frames", min: 1, seconds: true }] },
  smooth: { title: "Smoothing", verb: "moved",
    params: [{ k: "method", l: "Method", type: "select", opts: [["savgol", "Savitzky–Golay (keeps peaks)"], ["median", "running median (kills spikes)"], ["gaussian", "Gaussian"], ["mean", "running mean"]] },
      { k: "window", l: "Window", type: "num", unit: "frames", min: 3, step: 2, showIf: ["method", ["savgol", "median", "mean"]], seconds: true },
      { k: "order", l: "Polynomial order", type: "num", min: 1, max: 5, showIf: ["method", ["savgol"]] },
      { k: "sigma", l: "Sigma", type: "num", unit: "frames", step: 0.5, showIf: ["method", ["gaussian"]] }] },
  kalman: { title: "Kalman filter", verb: "smoothed or filled",
    params: [{ k: "noise", l: "Measurement noise", type: "num", unit: "px (sd)", step: 0.5, min: 0.1, help: "knoise" },
      { k: "accel", l: "Movement freedom", type: "num", unit: "px / frame² (sd)", step: 0.5, min: 0.01, help: "kaccel" },
      { k: "use_p", l: "Likelihood", type: "check", text: "unsure points count less" },
      { k: "max_gap", l: "Fill gaps up to", type: "num", unit: "frames", min: 0, seconds: true },
      { k: "gate", l: "Replace outliers", type: "num", unit: "σ (0 = off)", step: 0.5, min: 0 }] },
  swap: { title: "Swap identities", verb: "swapped", multiOnly: true,
    params: [{ k: "a", l: "Animal", type: "ind" }, { k: "b", l: "with", type: "ind" },
      { k: "start", l: "From frame", type: "frame" }, { k: "end", l: "to frame", type: "frame" }] },
};
const STEP_ORDER = ["likelihood", "bounds", "jumps", "speed", "skeleton", "interpolate", "smooth", "kalman", "swap"];

function renderSteps() {
  const el = $("#steps");
  if (!S.steps.length) {
    el.innerHTML = `<div class="card small muted">No steps yet: the data is used as it is. Use <b>✨ Suggest a cleaning recipe</b> in ① Check,
      or add steps yourself.</div>`;
  } else el.innerHTML = S.steps.map((st, k) => stepHtml(st, k)).join("");
  S.steps.forEach((st, k) => bindStep(st, k));
  renderStepResults(); renderManual(); renderReference(); updateViewLabels();
}
// ---- your own file (e.g. cleaned / smoothed in another program) next to the original
const FIND_ICON = { ok: "✓", warn: "⚠", bad: "⛔", info: "ℹ" };
function renderReference() {
  const r = S.reference, el = $("#refBody");
  $("#refShow").classList.toggle("hidden", !r || !!r.error);
  $("#refRemove").classList.toggle("hidden", !r);
  $("#refLoad").textContent = r ? "📂 Load another file…" : "📂 Load a file…";
  $("#refIntro").classList.toggle("hidden", !!r);
  if (!r) { el.innerHTML = ""; return; }
  if (r.error) { el.innerHTML = `<div class="reffind lv-bad">⛔ ${esc(r.name)} could not be read again: ${esc(r.error)}</div>`; return; }
  const f = r.info || {}, u = S.meta.coord_unit || "px", bits = [];
  if (f.removed) bits.push(`<b>${f.removed.toLocaleString()}</b> positions the original has are empty in your file`);
  if (f.filled) bits.push(`<b>${f.filled.toLocaleString()}</b> positions missing in the original are filled in your file`);
  if (f.moved) bits.push(`<b>${f.moved.toLocaleString()}</b> positions differ, on average ${fmtNum(f.mean_move)} ${u} (at most ${fmtNum(f.max_move)} ${u})`);
  el.innerHTML = `<div class="refname"><b>${esc(r.name)}</b> <span class="small muted">${esc(r.format)} · ${r.frames.toLocaleString()} frames · ${r.points} points</span></div>` +
    r.findings.map((x) => `<div class="reffind lv-${x.level}">${FIND_ICON[x.level]} ${esc(x.text)}</div>`).join("") +
    (bits.length ? `<div class="small refdiff">Compared with the original: ${bits.join(" · ")}.</div>` : "");
}
$("#refLoad").onclick = async () => {
  const d = await api("/api/pick-file", { prompt: "Choose your file to compare with the original (csv, xlsx, …)", kind: "data" }).catch((e) => toast(e.message, true));
  if (!d || !d.path) return;
  busy(true, "Reading your file…");
  try {
    const r = await api(`/api/reference/${S.sid}`, { path: d.path });
    S.reference = r.reference; renderReference();
    busy(false);
    if (S.reference.level === "bad") toast("Your file was loaded, but something does not match – read the remarks in ② Clean before comparing.", true, 8000);
    await startCompare(REF_ID);
  } catch (e) { toast(e.message, true, 9000); }
  finally { busy(false); }
};
$("#refShow").onclick = () => { if (S.cmp && S.cmp.id === REF_ID) { S.cmpWant = null; stopCompare(); } else startCompare(REF_ID); };
$("#refRemove").onclick = async () => {
  try {
    await api(`/api/reference/${S.sid}`, { path: null });
    if (S.cmp && S.cmp.id === REF_ID) stopCompare();
    S.reference = null; renderReference();
  } catch (e) { toast(e.message, true); }
};
function stepHtml(st, k) {
  const ui = STEP_UI[st.type], p = { ...(S.sys.step_defaults[st.type] || {}), ...(st.params || {}) };
  const rowsH = ui.params.map((q) => {
    if (q.hideIf && p[q.hideIf]) return "";
    if (q.showIf && !q.showIf[1].includes(p[q.showIf[0]])) return "";
    let inp = "";
    const v = p[q.k];
    if (q.type === "range") inp = `<span class="inline"><input type="range" data-k="${q.k}" min="${q.min}" max="${q.max}" step="${q.step}" value="${v}"><input type="number" data-k="${q.k}" min="${q.min}" max="${q.max}" step="${q.step}" value="${v}"></span>`;
    else if (q.type === "num") inp = `<span class="inline"><input type="number" data-k="${q.k}" value="${v}" ${q.min != null ? `min="${q.min}"` : ""} ${q.max != null ? `max="${q.max}"` : ""} step="${q.step || 1}">
      <span class="small muted">${q.unit || ""}${q.seconds && fps() ? ` = ${(v / fps()).toFixed(2)} s` : ""}</span>${q.help ? `<span class="info" data-help="${q.help}">i</span>` : ""}</span>`;
    else if (q.type === "check") inp = `<label class="chk"><input type="checkbox" data-k="${q.k}" ${v ? "checked" : ""}> ${q.text}</label>`;
    else if (q.type === "select") inp = `<select data-k="${q.k}">${q.opts.map(([o, l]) => `<option value="${o}" ${o === v ? "selected" : ""}>${l}</option>`).join("")}</select>`;
    else if (q.type === "ind") inp = `<select data-k="${q.k}"><option value=""></option>${S.meta.individuals.map((o) => `<option ${o === v ? "selected" : ""}>${esc(o)}</option>`).join("")}</select>`;
    else if (q.type === "frame") inp = `<span class="inline"><input type="number" data-k="${q.k}" value="${v}" min="0"><button class="small" data-here="${q.k}" title="Use the current frame">← here</button></span>`;
    return `<label class="lbl">${q.l}</label>${inp}`;
  }).join("");
  const sel = st.tracks && st.tracks !== "all" ? st.tracks : null;
  const picker = st.type === "swap" ? "" : `<details><summary>Applies to: <b>${sel ? sel.map(esc).join(", ") : "all points"}</b></summary>
    <div class="trackpick">${S.meta.bodyparts.map((b) => `<label class="chk small"><input type="checkbox" data-bp="${esc(b)}" ${!sel || sel.includes(b) ? "checked" : ""}> ${esc(b)}</label>`).join("")}</div></details>`;
  const warnP = ui.needsP && !S.meta.has_likelihood ? '<div class="res"><span class="warn">This file has no likelihood – this step does nothing.</span></div>' : "";
  return `<div class="step ${st.on === false ? "off" : ""}" data-k="${k}" data-id="${st.id}">
    <div class="sh"><span class="num">${k + 1}</span><span class="ttl">${ui.title}</span><span class="info" data-help="step_${st.type}" title="">i</span><span class="spacer"></span>
      <button class="small scmp" title="Compare: show the data before and after this step (in the video and the plots)">👁 Compare</button>
      <label class="chk small" title="Switch this step on / off"><input type="checkbox" class="son" ${st.on !== false ? "checked" : ""}></label>
      <button class="ghost sup" title="Move up" ${k === 0 ? "disabled" : ""}>↑</button><button class="ghost sdown" title="Move down" ${k === S.steps.length - 1 ? "disabled" : ""}>↓</button>
      <button class="ghost sdel" title="Remove this step">✕</button></div>
    <div class="desc">${esc(S.sys.step_info[st.type])}</div>
    <div class="params">${rowsH}</div>${picker}${warnP}<div class="res" data-res="${k}">…</div></div>`;
}
function bindStep(st, k) {
  const el = $(`.step[data-k="${k}"]`); if (!el) return;
  st.params = st.params || {};
  el.querySelectorAll("[data-k]").forEach((inp) => {
    const ev = inp.type === "range" ? "input" : "change";
    inp.addEventListener(ev, () => {
      const key = inp.dataset.k;
      let v = inp.type === "checkbox" ? inp.checked : inp.tagName === "SELECT" ? inp.value : +inp.value;
      st.params[key] = v;
      el.querySelectorAll(`[data-k="${key}"]`).forEach((o) => { if (o !== inp && o.type !== "checkbox") o.value = v; });
      const ui = STEP_UI[st.type];
      if (ui.params.some((q) => (q.hideIf === key) || (q.showIf && q.showIf[0] === key)) || ui.params.some((q) => q.seconds && q.k === key)) {
        setTimeout(() => { renderSteps(); }, 0);
      }
      S.cmpWant = st.id;                             // show what this change does
      saveStepsSoon();
    });
  });
  el.querySelector(".scmp").onclick = () => {      // (a pending save must not switch the comparison back)
    if (S.cmp && S.cmp.id === st.id) { S.cmpWant = null; stopCompare(); } else { S.cmpWant = st.id; startCompare(st.id); }
  };
  el.querySelectorAll("[data-here]").forEach((b) => (b.onclick = () => { st.params[b.dataset.here] = S.frame; renderSteps(); saveStepsSoon(); }));
  el.querySelector(".son").onchange = (e) => { st.on = e.target.checked; el.classList.toggle("off", !st.on); S.cmpWant = st.id; saveStepsSoon(); };
  el.querySelector(".sup").onclick = () => { S.steps.splice(k - 1, 0, S.steps.splice(k, 1)[0]); renderSteps(); saveStepsSoon(); };
  el.querySelector(".sdown").onclick = () => { S.steps.splice(k + 1, 0, S.steps.splice(k, 1)[0]); renderSteps(); saveStepsSoon(); };
  el.querySelector(".sdel").onclick = () => { S.steps.splice(k, 1); renderSteps(); saveStepsSoon(); };
  el.querySelectorAll("[data-bp]").forEach((cb) => (cb.onchange = () => {
    S.cmpWant = st.id;
    const on = [...el.querySelectorAll("[data-bp]")].filter((x) => x.checked).map((x) => x.dataset.bp);
    st.tracks = on.length === S.meta.bodyparts.length ? "all" : on;
    const sum = el.querySelector("summary b"); if (sum) sum.textContent = st.tracks === "all" ? "all points" : on.join(", ") || "nothing";
    saveStepsSoon();
  }));
}
function renderStepResults() {
  const total = S.n * S.T;
  const reps = S.reports || [];
  S.steps.forEach((st, k) => {
    const el = $(`[data-res="${k}"]`); if (!el) return;
    const r = reps[k];
    if (!r || r.id !== st.id) { el.innerHTML = '<span class="muted">computing…</span>'; return; }
    if (r.off) { el.innerHTML = '<span class="muted">switched off – nothing done</span>'; return; }
    const verb = STEP_UI[st.type].verb;
    const per = (r.per_track || []).map((v, t) => [v, t]).filter(([v]) => v > 0).sort((a, b) => b[0] - a[0]).slice(0, 3);
    const u = S.meta.coord_unit || "px";
    const moved = r.moved ? `<br>Points moved on average <b>${fmtNum(r.mean_move)} ${u}</b>, at most ${fmtNum(r.max_move)} ${u}
      <button class="linklike small" data-big="${k}">show where</button>` : "";
    el.innerHTML = `→ <b>${r.changed.toLocaleString()}</b> points ${verb} (${pct(r.changed / total, 2)})` +
      (per.length ? ` · most: ${per.map(([v, t]) => `${esc(S.tracks[t])} ${v.toLocaleString()}`).join(", ")}` : "") + moved +
      `<br><span class="muted">${esc(r.text)}</span>` + (r.warning ? `<br><span class="warn">⚠ ${esc(r.warning)}</span>` : "");
    const big = el.querySelector("[data-big]");
    if (big) big.onclick = async () => { if (!S.cmp || S.cmp.id !== st.id) await startCompare(st.id, true); gotoBiggest(r); };
  });
  renderSummary();
}
function renderSummary() {
  const s = S.summary; if (!s || !S.clean) return;
  let nanNow = 0; for (let i = 0; i < S.clean.length; i += 2) if (!isFinite(S.clean[i])) nanNow++;
  const tot = S.n * S.T;
  $("#cleanSummary").innerHTML = `<div class="ch"><b>Result</b><span class="small muted">of ${tot.toLocaleString()} points</span></div>
    <table class="sumtable">
      <tr><td><i class="lg" style="background:#9aa4aa"></i>missing in the original</td><td>${s.missing.total.toLocaleString()} (${pct(s.missing.frac)})</td></tr>
      <tr><td><i class="lg rem"></i>removed</td><td>${s.removed.total.toLocaleString()} (${pct(s.removed.frac)})</td></tr>
      <tr><td><i class="lg int"></i>filled by interpolation</td><td>${s.interpolated.total.toLocaleString()} (${pct(s.interpolated.frac)})</td></tr>
      <tr><td><i class="lg clean"></i>moved by smoothing</td><td>${s.smoothed.total.toLocaleString()} (${pct(s.smoothed.frac)})</td></tr>
      <tr><td><i class="lg man"></i>corrected by hand</td><td>${s.manual.total.toLocaleString()}</td></tr>
      <tr><td><b>without position now</b></td><td><b>${nanNow.toLocaleString()} (${pct(nanNow / tot)})</b></td></tr></table>
    <p class="small muted" style="margin:6px 0 0">See the whole effect with <b>Original</b> / <b>Both</b> above the video (grey = original, colour = cleaned),
      or what a single step does with its <b>👁 Compare</b> button.</p>`;
}
function renderManual() {
  const n = (S.manual || []).length;
  $("#manCount").textContent = n ? `${n} point${n > 1 ? "s" : ""}` : "none";
  $("#manUndo").disabled = !n; $("#manClear").disabled = !n;
}
$("#manUndo").onclick = () => sendManual([], { undo: true });
$("#manClear").onclick = () => { if (confirm("Remove all hand corrections of this file?")) sendManual([], { clear: true }); };

async function saveSteps() {
  if (!S.sid) return;
  S.steps.forEach((s) => { if (!s.id) s.id = uid(); });
  const sid = S.sid;
  try {
    const d = await api(`/api/steps/${sid}`, { steps: S.steps });
    if (sid !== S.sid) return;
    applyReports(d); setSaved(d.saved);
    await fetchClean(); await fetchVars();
    const want = S.cmpWant || (S.cmp && S.cmp.id); S.cmpWant = null;
    if (want === REF_ID) { /* your file does not depend on the recipe */ }
    else if (want && S.steps.some((x) => x.id === want)) await startCompare(want);
    else if (S.cmp) stopCompare();
    renderStepResults(); updateViewLabels(); drawAll();
    if ($("#checkWhich .on").dataset.w === "clean") runCheckSoon();
  } catch (e) { toast(e.message, true); }
}
const saveStepsSoon = debounce(saveSteps, 350);
$("#btnAddStep").onclick = (e) => {
  e.stopPropagation();
  const m = $("#addMenu");
  m.innerHTML = STEP_ORDER.filter((t) => !(STEP_UI[t].multiOnly && S.meta.individuals.length < 2))
    .map((t) => `<button data-t="${t}"><b>${STEP_UI[t].title}</b><small>${esc(S.sys.step_info[t])}</small></button>`).join("");
  m.classList.toggle("hidden");
  m.querySelectorAll("button").forEach((b) => (b.onclick = () => {
    const t = b.dataset.t, st = { id: uid(), type: t, on: true, tracks: "all", params: { ...S.sys.step_defaults[t] } };
    if (t === "likelihood") st.params.threshold = thr();
    if (t === "swap") { st.params.a = S.meta.individuals[0]; st.params.b = S.meta.individuals[1]; st.params.start = S.frame; st.params.end = Math.min(S.n - 1, S.frame + 30); }
    // a sensible place: filters before interpolation, smoothing last
    const rank = (x) => ["swap", "likelihood", "bounds", "jumps", "speed", "skeleton", "interpolate", "kalman", "smooth"].indexOf(x);
    let at = S.steps.findIndex((s) => rank(s.type) > rank(t)); if (at < 0) at = S.steps.length;
    S.steps.splice(at, 0, st); m.classList.add("hidden"); S.cmpWant = st.id; renderSteps(); saveSteps();
  }));
};
document.addEventListener("click", (e) => { if (!e.target.closest(".addrow")) $$(".menu").forEach((m) => m.classList.add("hidden")); });

// ============================================================================ ③ variables
const VAR_UI = {
  speed: { title: "Speed", pts: ["a"], extra: [{ k: "smooth", l: "Smooth", unit: "frames (0 = no)", def: 0 }] },
  accel: { title: "Acceleration", pts: ["a"], extra: [{ k: "smooth", l: "Smooth", unit: "frames", def: 5 }] },
  distance: { title: "Distance between 2 points", pts: ["a", "b"] },
  distance_fixed: { title: "Distance from a place", pts: ["a"], extra: [{ k: "x", l: "x", unit: "px", def: 0 }, { k: "y", l: "y", unit: "px", def: 0 }] },
  angle: { title: "Direction (angle) A→B", pts: ["a", "b"] },
  joint: { title: "Joint angle A–B–C", pts: ["a", "b", "c"] },
  angvel: { title: "Turning speed of A→B", pts: ["a", "b"] },
  centroid: { title: "New point: centre of points", multi: true },
  travelled: { title: "Distance travelled", pts: ["a"] },
  zone: { title: "In a zone (0 / 1)", pts: ["a"], zone: true },
  formula: { title: "Formula", formula: true },
};
function pointNames(before) {
  const names = S.meta.individuals.length > 1 ? [...S.tracks] : [...S.meta.bodyparts];
  for (const d of S.varDefs) { if (d === before) break; if (d.type === "centroid" && d.name) names.push(d.name); }
  return names;
}
function renderVars() {
  const el = $("#varList");
  if (!S.varDefs.length) { el.innerHTML = '<div class="card small muted">No variables yet. Add one below – e.g. <b>New point: centre of points</b> for the body centre, then <b>Speed</b> of that point.</div>'; return; }
  el.innerHTML = S.varDefs.map((d, k) => {
    const ui = VAR_UI[d.type] || { title: d.type }, p = d.params || {}, names = pointNames(d);
    const ptSel = (key, lab) => `<label class="lbl">${lab}</label><select data-p="${key}"><option value=""></option>${names.map((n) => `<option ${p[key] === n ? "selected" : ""}>${esc(n)}</option>`).join("")}</select>`;
    let body = "";
    if (ui.pts) body += ui.pts.map((key) => ptSel(key, key === "a" ? (ui.pts.length > 1 ? "A" : "Point") : key.toUpperCase())).join("");
    if (ui.extra) body += ui.extra.map((q) => `<label class="lbl">${q.l}</label><span class="inline"><input type="number" data-p="${q.k}" value="${p[q.k] ?? q.def}" step="any"> <span class="small muted">${q.unit}</span></span>`).join("");
    if (ui.multi) body += `<label class="lbl">Points</label><div class="ptsel">${names.map((n) => `<label class="chk small"><input type="checkbox" data-mp="${esc(n)}" ${(p.points || []).includes(n) ? "checked" : ""}> ${esc(n)}</label>`).join("")}</div>
      <label class="lbl"></label><label class="chk small" title="Otherwise the centre of the points that are there"><input type="checkbox" data-p="need_all" ${p.need_all ? "checked" : ""}> only when all points are there</label>`;
    if (ui.zone) body += `<label class="lbl">Zone</label><span class="inline"><select data-p="shape"><option value="rect" ${p.shape !== "circle" ? "selected" : ""}>rectangle</option><option value="circle" ${p.shape === "circle" ? "selected" : ""}>circle</option></select>
        <button class="small" data-draw>✎ Draw on the video</button></span>
      <label class="lbl"></label><span class="small muted">${p.shape === "circle" ? `centre ${fmtNum(+p.cx)}, ${fmtNum(+p.cy)} · radius ${fmtNum(+p.r)} px` : `x ${fmtNum(+p.x0)}–${fmtNum(+p.x1)}, y ${fmtNum(+p.y0)}–${fmtNum(+p.y1)} px`}</span>`;
    if (ui.formula) body += `<label class="lbl">Formula</label><textarea data-p="expr" spellcheck="false" placeholder="e.g. nose_x - tailbase_x">${esc(p.expr || "")}</textarea>
      <label class="lbl">Units</label><input type="text" data-p="units" value="${esc(p.units || "")}" placeholder="optional">
      <label class="lbl"></label><span class="small muted">Names: ${esc(formulaNames(d).slice(0, 14).join(", "))}${formulaNames(d).length > 14 ? "…" : ""} · <span class="info" data-help="formula">i</span></span>`;
    const inf = S.varInfo.find((v) => v.id === d.id) || {};
    const st = inf.stats;
    const stats = d.type === "centroid" ? `<div class="stats">◆ shown on the video and usable in other variables</div>` :
      st && st.mean != null ? `<div class="stats">${d.type === "zone" ? `inside ${pct(st.mean)} of the time${fps() ? ` (${(st.mean * st.valid * S.n / fps()).toFixed(1)} s)` : ""}` :
        `mean ${fmtNum(st.mean)} · median ${fmtNum(st.median)} · sd ${fmtNum(st.sd)} · ${fmtNum(st.min)} – ${fmtNum(st.max)}`} ${esc(inf.units || "")}${st.valid < 0.999 ? ` · ${pct(1 - st.valid)} missing` : ""}</div>` : "";
    return `<div class="var" data-k="${k}"><div class="vh"><input class="vname" value="${esc(d.name)}" title="Name (used in the saved table and in formulas)">
      <span class="vtype">${esc(ui.title)}</span>${d.type !== "centroid" ? `<label class="chk small" title="Show in the plots"><input type="checkbox" class="vplot" ${d.plot ? "checked" : ""}> plot</label>` : ""}
      <button class="ghost vdel" title="Remove">✕</button></div>
      <div class="params">${body}</div>${stats}${inf.error ? `<div class="err">⚠ ${esc(inf.error)}</div>` : ""}</div>`;
  }).join("");
  S.varDefs.forEach((d, k) => {
    const el2 = $(`.var[data-k="${k}"]`); d.params = d.params || {};
    el2.querySelector(".vname").onchange = (e) => { renameRefs(d, uniqueVarName(e.target.value.trim() || d.name, d)); d.auto = false; renderVars(); saveVars(); };
    const pl = el2.querySelector(".vplot"); if (pl) pl.onchange = (e) => { d.plot = e.target.checked; saveVars(); drawPlots(); };
    el2.querySelector(".vdel").onclick = () => { S.varDefs.splice(k, 1); renderVars(); saveVars(); };
    el2.querySelectorAll("[data-p]").forEach((inp) => (inp.onchange = () => {
      d.params[inp.dataset.p] = inp.type === "checkbox" ? inp.checked : inp.type === "number" ? +inp.value : inp.value;
      if (d.auto && ["a", "b", "c"].includes(inp.dataset.p)) { renameRefs(d, uniqueVarName(autoName(d), d)); }
      if (inp.dataset.p === "shape" || d.auto) renderVars();
      saveVars();
    }));
    el2.querySelectorAll("[data-mp]").forEach((cb) => (cb.onchange = () => {
      d.params.points = [...el2.querySelectorAll("[data-mp]")].filter((x) => x.checked).map((x) => x.dataset.mp); saveVars();
    }));
    const dr = el2.querySelector("[data-draw]"); if (dr) dr.onclick = () => startZone(d.id, d.params.shape === "circle" ? "circle" : "rect");
  });
}
function renameRefs(d, name) {   // a renamed new point: variables that use it follow
  if (d.type === "centroid") S.varDefs.forEach((v) => { const p = v.params || {};
    ["a", "b", "c"].forEach((k) => { if (p[k] === d.name) p[k] = name; });
    if (p.points) p.points = p.points.map((x) => (x === d.name ? name : x)); });
  d.name = name;
}
function formulaNames(d) {
  const id = (s) => { s = String(s).replace(/\W+/g, "_").replace(/^_+|_+$/g, ""); return /^\d/.test(s) || !s ? "v_" + s : s; };
  const out = [];
  pointNames(d).forEach((n) => out.push(id(n) + "_x", id(n) + "_y"));
  for (const v of S.varDefs) { if (v === d) break; if (v.type !== "centroid") out.push(id(v.name)); }
  out.push("frame", "t");
  return out;
}
function autoName(d) {
  const p = d.params || {};
  return ({ speed: `speed ${p.a}`, accel: `accel ${p.a}`, distance: `${p.a}–${p.b}`, distance_fixed: `dist ${p.a}`, angle: `angle ${p.a}→${p.b}`,
    joint: `angle at ${p.b}`, angvel: `turning ${p.a}→${p.b}`, centroid: "centre", travelled: `travelled ${p.a}`, zone: `in zone (${p.a})`, formula: "formula" }[d.type] || d.type);
}
function uniqueVarName(base, skip) {
  let n = base, k = 2; while (S.varDefs.some((v) => v !== skip && v.name === n)) n = `${base} ${k++}`; return n;
}
$("#btnAddVar").onclick = (e) => {
  e.stopPropagation();
  const m = $("#varMenu");
  m.innerHTML = Object.entries(VAR_UI).map(([t, u]) => `<button data-t="${t}"><b>${u.title}</b><small>${esc(S.sys.var_info[t])}</small></button>`).join("");
  m.classList.toggle("hidden");
  m.querySelectorAll("button").forEach((b) => (b.onclick = () => {
    const t = b.dataset.t, ui = VAR_UI[t], bp = S.meta.bodyparts, sel = S.meta.individuals.length > 1 ? S.tracks[S.sel] : bp[bpOf(S.sel)];
    const p = {};
    if (ui.pts) ui.pts.forEach((k, j) => (p[k] = j === 0 ? sel : bp[(bpOf(S.sel) + j) % bp.length]));
    if (ui.extra) ui.extra.forEach((q) => (p[q.k] = q.def));
    if (ui.multi) p.points = bp.slice(0, Math.min(3, bp.length));
    if (ui.zone) { const [x0, y0, x1, y1] = world(); Object.assign(p, { shape: "rect", x0: +(x0 + (x1 - x0) * 0.3).toFixed(0), x1: +(x0 + (x1 - x0) * 0.7).toFixed(0), y0: +(y0 + (y1 - y0) * 0.3).toFixed(0), y1: +(y0 + (y1 - y0) * 0.7).toFixed(0) }); }
    if (ui.formula) p.expr = "";
    const d = { id: uid(), name: "", type: t, params: p, plot: t !== "centroid" && t !== "formula", auto: true };
    d.name = uniqueVarName(autoName(d), d);
    S.varDefs.push(d);
    m.classList.add("hidden"); renderVars(); saveVars();
    if (ui.zone) toast("Draw the zone on the video with ✎ Draw on the video.");
  }));
};
async function saveVars() {
  try {
    const d = await api(`/api/config/${S.sid}`, { variables: S.varDefs });
    S.varInfo = d.vars; setSaved(d.saved);
    await fetchVars(); renderVars(); renderPoints(); renderEgo(); renderZones(); drawAll();
  } catch (e) { toast(e.message, true); }
}
function renderCalib() {
  const v = S.meta.video;
  $("#cFps").value = S.calib.fps || ""; $("#cFps").placeholder = v && v.fps ? `${+v.fps.toFixed(3)} (video)` : "unknown";
  $("#cFpsNote").textContent = v && v.fps ? "fps (empty = from the video)" : "fps";
  $("#cScale").value = S.calib.px_per_unit || ""; $("#cUnit").value = S.calib.unit || "cm";
}
async function saveCalib() {
  S.calib = { fps: +$("#cFps").value || null, px_per_unit: +$("#cScale").value || null, unit: $("#cUnit").value };
  try {
    const d = await api(`/api/config/${S.sid}`, { calib: S.calib });
    S.varInfo = d.vars; S.meta.fps = d.fps; setSaved(d.saved);
    await fetchVars(); renderVars(); renderPoints(); renderSteps(); drawAll(); setFrame(S.frame, true);
  } catch (e) { toast(e.message, true); }
}
["#cFps", "#cScale", "#cUnit"].forEach((s) => ($(s).onchange = saveCalib));

// ============================================================================ display
function renderDisplay() {
  const d = S.display;
  $("#dSize").value = d.size; $("#dColor").value = d.colorBy; $("#dTrail").value = d.trail; $("#dNames").checked = d.names;
  $("#dHideLow").checked = d.hideLow; $("#dSkel").checked = d.skeleton; $("#dZones").checked = d.zones;
  $("#vBright").value = d.bright; $("#vContrast").value = d.contrast; $("#vGray").checked = d.gray; $("#vDim").value = d.dim;
  renderSkeleton();
}
const saveDisplay = debounce(() => { if (S.sid) api(`/api/config/${S.sid}`, { display: S.display }).then((d) => setSaved(d.saved)).catch(() => {}); }, 500);
[["#dSize", "size", "+"], ["#dColor", "colorBy", ""], ["#dTrail", "trail", "+"], ["#dNames", "names", "c"], ["#dHideLow", "hideLow", "c"],
  ["#dSkel", "skeleton", "c"], ["#dZones", "zones", "c"], ["#vBright", "bright", "+"], ["#vContrast", "contrast", "+"], ["#vGray", "gray", "c"], ["#vDim", "dim", "+"]]
  .forEach(([sel, k, kind]) => {
    const el = $(sel);
    el.addEventListener(el.type === "range" ? "input" : "change", () => {
      S.display[k] = kind === "c" ? el.checked : kind === "+" ? +el.value : el.value;
      if (["bright", "contrast", "gray"].includes(k)) { S.lastImg = null; setFrame(S.frame, true); }
      if (k === "colorBy") { renderPoints(); renderQuality(); }
      drawViewer(); saveDisplay();
    });
  });
function renderSkeleton() {
  const bp = S.meta.bodyparts;
  $("#skList").innerHTML = S.skeleton.length ? S.skeleton.map(([a, b], k) => `<span class="skedge">${esc(a)} – ${esc(b)}<button data-k="${k}" title="Remove">✕</button></span>`).join("")
    : '<span class="small muted">No skeleton. Add lines between body parts below.</span>';
  $$("#skList button").forEach((b) => (b.onclick = () => { S.skeleton.splice(+b.dataset.k, 1); saveSkeleton(); }));
  const opts = bp.map((b) => `<option>${esc(b)}</option>`).join("");
  $("#skA").innerHTML = opts; $("#skB").innerHTML = opts; if (bp.length > 1) $("#skB").selectedIndex = 1;
}
async function saveSkeleton() {
  renderSkeleton(); drawViewer();
  try {
    const d = await api(`/api/config/${S.sid}`, { skeleton: S.skeleton });
    setSaved(d.saved);
    if (d.reports) { applyReports(d); await fetchClean(); renderStepResults(); drawAll(); }
    runCheckSoon();
  } catch (e) { toast(e.message, true); }
}
$("#skAdd").onclick = () => {
  const a = $("#skA").value, b = $("#skB").value;
  if (a === b || S.skeleton.some(([x, y]) => (x === a && y === b) || (x === b && y === a))) return;
  S.skeleton.push([a, b]); saveSkeleton();
};
$("#skDefault").onclick = () => { S.skeleton = (S.meta.default_skeleton || []).map((e) => [...e]); saveSkeleton(); if (!S.skeleton.length) toast("The file (or DeepLabCut config.yaml) has no skeleton."); };
$("#skChain").onclick = () => { const bp = S.meta.bodyparts; S.skeleton = bp.slice(1).map((b, k) => [bp[k], b]); saveSkeleton(); };
$("#skClear").onclick = () => { S.skeleton = []; saveSkeleton(); };
async function pickVideo() {
  const d = await api("/api/pick-file", { prompt: "Choose the video of this tracking file", kind: "video" }).catch((e) => toast(e.message, true));
  if (!d || !d.path) return;
  busy(true, "Opening the video…");
  try {
    const r = await api(`/api/video/${S.sid}`, { path: d.path });
    S.meta = r.meta; applyReports(r); S.frameCache.clear(); S.lastImg = null;
    const raw = await apiBin(`/api/raw/${S.sid}`); S.raw = new Float32Array(raw.buf);
    await fetchClean(); if (S.cmp) await startCompare(S.cmp.id, true);
    $("#noVideo").classList.add("hidden"); $("#videoName").textContent = S.meta.video.name;
    renderPoints(); renderCalib(); fitView(); setFrame(S.frame, true); drawAll();
  } catch (e) { toast(e.message, true); }
  finally { busy(false); }
}
$("#btnPickVideo").onclick = pickVideo; $("#btnPickVideo2").onclick = pickVideo;

// ============================================================================ ④ save / export
function renderExport() {
  const s = S.settings;
  $("#eFormat").value = s.export_format; $("#eLike").value = s.export_likelihood; $("#eLong").checked = s.export_long;
  $("#eVirt").checked = s.export_virtual; $("#eDec").value = s.export_decimals;
  $("#eEgo").checked = !!s.export_ego; $("#eHeat").checked = s.export_heatmap !== false;
  const fmtSame = $("#eFormat option[value=same]");
  fmtSame.textContent = { "sleap-h5": "same format (SLEAP analysis .h5)", dlc: "same format (DeepLabCut .csv)", "dlc-ma": "same format (DeepLabCut .csv)",
    generic: "same table, cleaned values", anipose: "same format (Anipose .csv)", nwb: "same format (NWB)" }[S.meta.fmt] || "DeepLabCut-style .csv";
  $("#rStart").value = 0; $("#rEnd").value = S.n - 1; $("#rStart").max = $("#rEnd").max = S.n - 1;
  $("#renderCard").classList.toggle("hidden", !S.meta.video); $("#dlcCard").classList.toggle("hidden", !S.meta.video);
  $("#exportRes").innerHTML = "";
  const others = (S.scan ? S.scan.datasets : []).filter((x) => x.id !== S.sid);
  $("#batchList").innerHTML = others.length ? others.map((x) => `<label><input type="checkbox" data-id="${x.id}"> ${esc(x.label)} <span class="small muted">${esc(baseName(x.rel))}</span><span class="st" data-st="${x.id}"></span></label>`).join("")
    : '<span class="small muted">No other files in this folder.</span>';
  $("#btnBatch").disabled = !others.length;
}
[["#eFormat", "export_format"], ["#eLike", "export_likelihood"], ["#eLong", "export_long"], ["#eVirt", "export_virtual"], ["#eDec", "export_decimals"],
  ["#eEgo", "export_ego"], ["#eHeat", "export_heatmap"]].forEach(([sel, k]) =>
  ($(sel).onchange = (e) => { S.settings[k] = e.target.type === "checkbox" ? e.target.checked : e.target.type === "number" ? +e.target.value : e.target.value; api("/api/settings", { [k]: S.settings[k] }).catch(() => {}); }));
function exportOpts() { return { format: $("#eFormat").value, likelihood: $("#eLike").value, long: $("#eLong").checked, virtual: $("#eVirt").checked, decimals: +$("#eDec").value,
  ego: $("#eEgo").checked, heatmap: $("#eHeat").checked }; }
$("#btnExport").onclick = async () => {
  $("#btnExport").disabled = true;
  try {
    const d = await api(`/api/export/${S.sid}`, exportOpts());
    $("#exportRes").innerHTML = `<p>✔ Saved in <button class="linklike" data-rev="${esc(d.folder)}">${esc(d.folder)}</button></p>` +
      d.files.map((f) => `<div class="file">📄 <code title="${esc(f)}">${esc(baseName(f))}</code><button class="linklike small" data-rev="${esc(f)}">show</button></div>`).join("");
    $$("#exportRes [data-rev]").forEach((b) => (b.onclick = () => api("/api/reveal", { path: b.dataset.rev }).catch((e) => toast(e.message, true))));
    if (d.notes && d.notes.length) $("#exportRes").innerHTML += d.notes.map((n) => `<p class="small warn">⚠ ${esc(n)}</p>`).join("");
    toast("✔ Saved – the report explains every change.");
  } catch (e) { toast(e.message, true, 8000); }
  finally { $("#btnExport").disabled = false; }
};
$("#bAll").onclick = () => $$("#batchList input").forEach((c) => (c.checked = true));
$("#bNone").onclick = () => $$("#batchList input").forEach((c) => (c.checked = false));
$("#btnBatch").onclick = async () => {
  const ids = $$("#batchList input:checked").map((c) => c.dataset.id);
  if (!ids.length) { toast("Tick the files first."); return; }
  if (!confirm(`Apply this recipe to ${ids.length} file(s) and save them? Their own cleaning recipes are replaced (hand corrections stay).`)) return;
  try {
    await api("/api/batch", { from: S.sid, ids, options: exportOpts() });
    $("#btnBatch").disabled = true;
    const iv = setInterval(async () => {
      const d = await api("/api/batch").catch(() => null); if (!d) return;
      d.items.forEach((it) => { const el = $(`[data-st="${it.id}"]`); if (el) { el.textContent = { waiting: "waiting", running: "working…", done: "✔ " + it.text, failed: "✕ " + it.text, cancelled: "cancelled" }[it.status]; el.className = "st " + it.status; } });
      if (!d.running) {
        clearInterval(iv); $("#btnBatch").disabled = false;
        const ok = d.items.filter((x) => x.status === "done").length;
        $("#batchRes").innerHTML = `<p class="small">✔ ${ok} of ${d.items.length} saved (each in its own <b>trackkit</b> folder).</p>`;
        S.scan.datasets.forEach((x) => { if (ids.includes(x.id)) x.saved = true; });
      }
    }, 700);
  } catch (e) { toast(e.message, true); }
};
$("#btnLoadRecipe").onclick = async () => {
  const d = await api("/api/pick-file", { prompt: "Choose a TrackKit recipe (…_recipe.json)" }).catch((e) => toast(e.message, true));
  if (!d || !d.path) return;
  try {
    const r = await api(`/api/recipe/${S.sid}`, { path: d.path });
    const st = r.meta.state; S.meta = r.meta;
    S.steps = st.steps; S.varDefs = st.variables; S.skeleton = st.skeleton; S.calib = st.calib; S.display = { ...DISPLAY_DEFAULTS, ...st.display };
    applyReports(r); await fetchClean(); await fetchVars();
    renderSteps(); renderVars(); renderDisplay(); renderCalib(); renderPoints(); drawAll(); runCheckSoon();
    toast("✔ Recipe loaded.");
  } catch (e) { toast(e.message, true); }
};

// ============================================================================ 3D views
function renderPlane() {
  const is3 = S.meta.dims === 3;
  $("#planeSel").classList.toggle("hidden", !is3);
  $$("#planeSel button").forEach((b) => b.classList.toggle("on", b.dataset.p === (S.meta.plane || "xy")));
}
$$("#planeSel button").forEach((b) => (b.onclick = async () => {
  if (!S.sid || b.dataset.p === S.meta.plane) return;
  S.display.plane = b.dataset.p;
  busy(true, "Turning the view…");
  try {
    const d = await api(`/api/config/${S.sid}`, { display: S.display });
    if (d.meta) { S.meta = d.meta; }
    S.raw = new Float32Array((await apiBin(`/api/raw/${S.sid}`)).buf);
    if (S.cmp) await startCompare(S.cmp.id, true);
    await fetchClean(); await fetchVars();
    renderPlane(); fitView(); drawAll();
  } catch (e) { toast(e.message, true); }
  finally { busy(false); }
}));

// ============================================================================ align to the animal (egocentric)
function egoPointNames() { return [...(S.meta.individuals.length > 1 ? S.tracks : S.meta.bodyparts), ...S.vars.points]; }
function renderEgo() {
  const e = S.display.ego, names = egoPointNames();
  const opts = (v) => `<option value=""></option>` + names.map((n) => `<option ${n === v ? "selected" : ""}>${esc(n)}</option>`).join("");
  if (!e.heading) { e.heading = names.find((n) => /nose|head|snout/i.test(n)) || names[0] || ""; e.auto = true; }
  if (!e.origin || (e.auto && S.vars.points.length && !S.vars.points.includes(e.origin))) {   // a centre: a new point, else a body part of the same animal
    const same = (n) => !n.includes("/") || n.split("/")[0] === e.heading.split("/")[0];
    e.origin = S.vars.points[0] || names.find((n) => same(n) && n !== e.heading && /cent|body|back|spine|mid|neck/i.test(n))
      || names.find((n) => same(n) && n !== e.heading && /tail|base/i.test(n)) || names.find((n) => same(n) && n !== e.heading) || "";
    e.auto = true;
  }
  $("#egoOrigin").innerHTML = opts(e.origin); $("#egoHeading").innerHTML = opts(e.heading);
  $("#egoOn").checked = !!e.on;
  $("#btnEgo").classList.toggle("hidden", !e.on); $("#btnEgo").classList.toggle("on", !!e.on);
}
function setEgo(patch) {
  Object.assign(S.display.ego, patch);
  if (!S.display.ego.on) S.ego = null;
  renderEgo(); fitView(); drawViewer(); saveDisplay();
}
$("#egoOn").onchange = (e) => setEgo({ on: e.target.checked });
$("#egoOrigin").onchange = (e) => setEgo({ origin: e.target.value, auto: false });
$("#egoHeading").onchange = (e) => setEgo({ heading: e.target.value, auto: false });
$("#btnEgo").onclick = () => setEgo({ on: false });

// ============================================================================ zones and heatmap
async function renderZones() {
  const zs = S.varDefs.filter((d) => d.type === "zone");
  $("#zoneCard").classList.toggle("hidden", !zs.length);
  $("#zMin").value = S.analysis.min_frames || 1;
  let d;
  try { d = await api(`/api/zones/${S.sid}`, undefined, "GET"); } catch (e) { return; }
  if (!d) return;
  const u = d.unit, f = (v, k = 1) => (v == null ? "–" : (+v).toFixed(k));
  $("#zoneTable").innerHTML = d.zones.length ? `<div class="ztwrap"><table class="zt"><tr><th>zone</th><th>time in (${u})</th><th>%</th><th>entries</th>
      <th title="first frame inside (0 if it starts inside)">first in (${u})</th><th title="first entry from outside">1st entry (${u})</th><th>mean visit (${u})</th></tr>` +
    d.zones.map((z) => `<tr><td title="${esc(z.point || "")}">${esc(z.name)}</td><td>${f(z.time_inside)}</td><td>${z.fraction == null ? "–" : (z.fraction * 100).toFixed(1)}</td>
      <td>${z.entries}${z.starts_inside ? "*" : ""}</td><td>${f(z.latency)}</td><td>${f(z.latency_entry)}</td><td>${f(z.mean_visit)}</td></tr>`).join("") +
    `</table></div>${d.zones.some((z) => z.starts_inside) ? '<p class="small muted">* starts inside: the first visit is not counted as an entry.</p>' : ""}` : "";
  const pts = d.points || [];
  const hp = S.analysis.heat_point || d.heat_point;
  $("#hPoint").innerHTML = pts.map((n) => `<option ${n === hp ? "selected" : ""}>${esc(n)}</option>`).join("");
  $("#hBins").value = S.analysis.heat_bins || 64; $("#hSigma").value = S.analysis.heat_sigma ?? 1.5;
  $("#heatCard").classList.toggle("hidden", S.meta.dims === 3);
  if (!$("#heatBox").classList.contains("hidden")) showHeat();
}
async function saveAnalysis(patch) {
  Object.assign(S.analysis, patch);
  try { const d = await api(`/api/config/${S.sid}`, { analysis: S.analysis }); setSaved(d.saved); } catch (e) { toast(e.message, true); }
  renderZones();
}
$("#zMin").onchange = (e) => saveAnalysis({ min_frames: Math.max(1, Math.round(+e.target.value || 1)) });
$("#hPoint").onchange = (e) => saveAnalysis({ heat_point: e.target.value });
$("#hBins").onchange = (e) => saveAnalysis({ heat_bins: clamp(Math.round(+e.target.value || 64), 8, 256) });
$("#hSigma").onchange = (e) => saveAnalysis({ heat_sigma: clamp(+e.target.value || 0, 0, 10) });
function showHeat() {
  $("#heatBox").classList.remove("hidden");
  $("#heatImg").src = `/api/heatmap/${S.sid}?` + qs({ point: $("#hPoint").value, bins: $("#hBins").value, sigma: $("#hSigma").value, t: Date.now() });
  $("#btnHeat").textContent = "Refresh";
}
$("#btnHeat").onclick = showHeat;
$("#heatImg").onclick = (e) => e.target.classList.toggle("big");

// ============================================================================ video with the points, frames for DeepLabCut
$$("[data-rhere]").forEach((b) => (b.onclick = () => { $("#" + b.dataset.rhere).value = S.frame; }));
$("#rAll").onclick = () => { $("#rStart").value = 0; $("#rEnd").value = S.n - 1; };
function trackJob(onDone) {
  $("#jobBox").classList.remove("hidden"); $("#jobRes").innerHTML = ""; $("#jobBar").style.width = "0";
  $("#btnRender").disabled = $("#btnDlc").disabled = true;
  const iv = setInterval(async () => {
    const d = await api("/api/job", undefined, "GET").catch(() => null); if (!d) return;
    $("#jobBar").style.width = d.total ? `${(100 * d.done / d.total).toFixed(1)}%` : "0";
    $("#jobRes").textContent = d.total ? `${d.done.toLocaleString()} / ${d.total.toLocaleString()}` : "starting…";
    if (d.running) return;
    clearInterval(iv); $("#btnRender").disabled = $("#btnDlc").disabled = false;
    if (d.error) { $("#jobRes").innerHTML = d.error === "cancelled" ? "Stopped." : `<span class="warn">⚠ ${esc(d.error)}</span>`; return; }
    onDone(d.result);
  }, 500);
}
const revealBtn = (p, label) => `<button class="linklike small" data-rev="${esc(p)}">${esc(label)}</button>`;
function bindReveal(root) { root.querySelectorAll("[data-rev]").forEach((b) => (b.onclick = () => api("/api/reveal", { path: b.dataset.rev }).catch((e) => toast(e.message, true)))); }
$("#jobCancel").onclick = () => api("/api/job/cancel", {}).catch(() => {});
$("#btnRender").onclick = async () => {
  const d = S.display, a = +$("#rStart").value || 0, b = Math.min(S.n - 1, +$("#rEnd").value || 0);
  if (b < a) { toast("The end frame is before the start frame.", true); return; }
  const body = { start: a, end: b, which: $("#rWhich").value, scale: +$("#rScale").value, speed: +$("#rSpeed").value,
    size: +d.size, trail: +d.trail, names: d.names, skeleton: d.skeleton, zones: d.zones, dim: +d.dim, hide_low: d.hideLow,
    colors: S.tracks.map((_, t) => colorOf(t)), visible: [...S.visible] };
  try {
    await api(`/api/render/${S.sid}`, body);
    $("#jobWhat").textContent = `🎬 Making the video (${(b - a + 1).toLocaleString()} frames)`;
    trackJob((r) => {
      $("#jobRes").innerHTML = `✔ ${revealBtn(r.path, baseName(r.path))} · ${r.size[0]}×${r.size[1]} · ${r.fps.toFixed(1)} fps`;
      bindReveal($("#jobRes")); toast("✔ Video saved.");
    });
  } catch (e) { toast(e.message, true, 8000); }
};
$("#btnDlc").onclick = async () => {
  try {
    const r0 = await api(`/api/dlcframes/${S.sid}`, { n: +$("#dN").value || 20, min_gap: +$("#dGap").value || 30, prefill: $("#dPrefill").value, threshold: thr() });
    $("#jobWhat").textContent = `🏷 Extracting ${r0.n} frames`;
    trackJob((r) => {
      $("#jobRes").innerHTML = `✔ ${r.images} frames in ${revealBtn(r.folder, r.folder)}<br>Frames: ${r.frames.join(", ")}<br>
        Scorer <b>${esc(r.scorer)}</b>${r.config ? ` (from ${esc(r.config)})` : " – no DeepLabCut config.yaml found above the data"} ·
        read ${revealBtn(r.readme, "README_DeepLabCut.txt")} for the next steps.`;
      bindReveal($("#jobRes"));
    });
  } catch (e) { toast(e.message, true, 8000); }
};

// ============================================================================ tabs, layout, keys
function tabTo(name) {
  $$("#tabs button").forEach((b) => b.classList.toggle("on", b.dataset.tab === name));
  $$(".tab").forEach((t) => t.classList.toggle("hidden", t.dataset.tab !== name));
}
$$("#tabs button").forEach((b) => (b.onclick = () => tabTo(b.dataset.tab)));
function resizeAll() {
  const a = resizeCanvas(VC); resizeCanvas(TL); resizeCanvas(PC); resizeCanvas(PK);
  if (a || !VIEW.fit) keepView();
}
function drawAll() { if (!S.meta || !S.clean) return; drawViewer(); drawTimeline(); drawPlots(); }
window.addEventListener("resize", () => { if (S.meta) { resizeAll(); drawAll(); } });
if (window.ResizeObserver) new ResizeObserver(() => { if (S.meta && !$("#work").classList.contains("hidden")) { resizeAll(); drawAll(); } }).observe($("#viewer"));
document.addEventListener("keydown", (e) => {
  if (e.target.matches("input, textarea, select") && e.key !== "Escape") return;
  if (!$("#helpModal").classList.contains("hidden") || $("#work").classList.contains("hidden")) {
    if (e.key === "Escape") closeModals();
    return;
  }
  const k = e.key;
  if (k === " ") { e.preventDefault(); S.playing ? stopPlay() : startPlay(); }
  else if (k === "ArrowRight") { e.preventDefault(); setFrame(S.frame + (e.shiftKey ? 10 : 1)); }
  else if (k === "ArrowLeft") { e.preventDefault(); setFrame(S.frame - (e.shiftKey ? 10 : 1)); }
  else if (k === "Home") setFrame(0); else if (k === "End") setFrame(S.n - 1);
  else if (k === "]") nextProblem(1); else if (k === "[") nextProblem(-1);
  else if (k === "e" || k === "E") setEditing(!S.editing);
  else if ((k === "Delete" || k === "Backspace") && S.editing) { e.preventDefault(); manualKey("delete"); }
  else if ((k === "r" || k === "R") && S.editing) manualKey("restore");
  else if (k === "h" || k === "H") openHelp();
  else if (k === "ArrowUp" || k === "ArrowDown") { e.preventDefault(); selectTrack(clamp(S.sel + (k === "ArrowUp" ? -1 : 1), 0, S.T - 1)); }
  else if (k === "Escape") { S.measuring = null; S.zoneDraw = null; hint(""); if (S.editing) setEditing(false); closeModals(); drawViewer(); }
});

// ============================================================================ help, info pop-ups, modals
function closeModals() { $$(".modal").forEach((m) => m.classList.add("hidden")); }
$$("[data-close]").forEach((b) => (b.onclick = closeModals));
$$(".modal").forEach((m) => m.addEventListener("click", (e) => { if (e.target === m) closeModals(); }));
function openHelp(id) {
  const nav = $("#helpNav");
  nav.innerHTML = HELP.map((h) => `<button data-h="${h.id}">${esc(h.title)}</button>`).join("");
  const show = (hid) => {
    const h = HELP.find((x) => x.id === hid) || HELP[0];
    $("#helpBody").innerHTML = `<h3>${esc(h.title)}</h3>` + h.html; $("#helpBody").scrollTop = 0;
    $$("#helpNav button").forEach((b) => b.classList.toggle("on", b.dataset.h === h.id));
  };
  $$("#helpNav button").forEach((b) => (b.onclick = () => show(b.dataset.h)));
  show(id); $("#helpModal").classList.remove("hidden");
}
$("#btnHelp").onclick = () => openHelp(); $("#btnHelp2").onclick = () => openHelp();
document.addEventListener("mouseover", (e) => {
  const i = e.target.closest(".info[data-help]");
  const pop = $("#pop");
  if (!i) { pop.classList.add("hidden"); return; }
  const txt = TIPS[i.dataset.help] || (i.dataset.help.startsWith("step_") ? "Click for a detailed explanation of this step: what it does and exactly how it changes the data." : "");
  if (!txt) return;
  pop.innerHTML = txt; pop.classList.remove("hidden");
  const r = i.getBoundingClientRect(), pw = pop.offsetWidth, ph = pop.offsetHeight;
  pop.style.left = clamp(r.left - pw / 2, 8, window.innerWidth - pw - 8) + "px";
  pop.style.top = (r.bottom + ph + 12 > window.innerHeight ? r.top - ph - 8 : r.bottom + 8) + "px";
});
document.addEventListener("click", (e) => { const i = e.target.closest(".info[data-help]"); if (i && i.dataset.help.startsWith("step_")) openHelp(i.dataset.help.slice(5)); });
$("#btnQuit").onclick = async () => { if (!confirm("Quit TrackKit? (Your work is saved.)")) return; await api("/api/quit", {}).catch(() => {}); document.body.innerHTML = '<p style="padding:40px;font:16px sans-serif">TrackKit has stopped. You can close this window.</p>'; };

// ============================================================================ settings window
async function renderSettingsModal() {
  $("#setVersion").textContent = S.sys.version;
  $("#s_update_check").checked = !!S.settings.update_check;
  $("#s_update_auto").checked = !!S.settings.update_auto;
  $("#s_frame_width").value = String(S.settings.frame_width); $("#s_jpeg_quality").value = S.settings.jpeg_quality;
  const st = await api("/api/app-status").catch(() => null);
  if (!st) return;
  $("#autostart").checked = !!st.autostart;
  const mac = /Mac/.test(navigator.platform);
  if (st.installed) {
    $("#appStatus").innerHTML = `<b>✔ TrackKit is installed as an app.</b> Use it from ${mac ? "Applications / Launchpad – and keep it in the Dock" : "the Start menu – right-click its taskbar icon → Pin to taskbar"}.`;
    $("#btnInstallApp").classList.add("hidden");
  } else {
    $("#btnInstallApp").classList.remove("hidden");
    if (!st.browser) $("#installRes").textContent = "Needs Chrome, Edge or Brave.";
  }
  if (S.sys.shortcut || st.launcher) $("#iconText").textContent = "(✔ created)";
}
$("#btnSettings").onclick = () => { renderSettingsModal(); $("#settingsModal").classList.remove("hidden"); };
$("#btnSetCheck").onclick = () => { closeModals(); openUpdates(); };
["update_check", "update_auto"].forEach((k) => ($("#s_" + k).onchange = (e) => saveSettings({ [k]: e.target.checked })));
$("#s_frame_width").onchange = (e) => { saveSettings({ frame_width: +e.target.value }); S.frameCache.clear(); };
$("#s_jpeg_quality").onchange = (e) => { saveSettings({ jpeg_quality: +e.target.value }); S.frameCache.clear(); };
async function saveSettings(p) { try { const d = await api("/api/settings", p); S.settings = d.settings; } catch (e) { toast(e.message, true); } }
$("#btnMakeIcon").onclick = async () => {
  $("#btnMakeIcon").disabled = true;
  try { const d = await api("/api/shortcut", { desktop: true }); S.sys.shortcut = true; $("#iconText").textContent = "(✔ created)"; toast("✔ App icon created. " + esc(d.hint), false, 12000); }
  catch (e) { toast(e.message, true, 8000); }
  $("#btnMakeIcon").disabled = false;
};
let installPrompt = null;
window.addEventListener("beforeinstallprompt", (e) => { e.preventDefault(); installPrompt = e; drawInstallBox(); });
window.addEventListener("appinstalled", () => {
  installPrompt = null;
  const mac = /Mac/.test(navigator.platform);
  $("#installBox").innerHTML = `<p><b>✔ TrackKit is installed.</b></p><ol class="small">
    <li>${mac ? "It is in your <b>Applications</b> folder (also Launchpad and Spotlight). While it is open, right-click its Dock icon → <i>Options</i> → <b>Keep in Dock</b>."
               : "It is in the <b>Start menu</b>. While it is open, right-click its taskbar icon → <b>Pin to taskbar</b>."}</li>
    <li>From now on, open TrackKit with that icon.</li><li>You can close this browser tab.</li></ol>`;
});
if ("serviceWorker" in navigator) navigator.serviceWorker.register("/sw.js").catch(() => { /* not essential */ });
function drawInstallBox() {
  const box = $("#installBox"); if (!box) return;
  if (installPrompt) {
    box.innerHTML = '<p><button class="go big" id="btnDoInstall">⬇ Install TrackKit</button></p>';
    $("#btnDoInstall").onclick = async () => { installPrompt.prompt(); await installPrompt.userChoice.catch(() => null); };
  } else if (!box.innerHTML.includes("✔")) {
    box.innerHTML = `<p class="small">Use your browser's install option:</p><ul class="small">
      <li><b>Chrome / Brave</b>: the install icon ⊕ at the right of the address bar, or menu ⋮ → <i>Cast, save and share</i> → <b>Install page as app…</b></li>
      <li><b>Edge</b>: menu … → <i>Apps</i> → <b>Install this site as an app</b></li></ul>`;
  }
}
$("#btnInstallApp").onclick = async () => {
  if (installPrompt) { installPrompt.prompt(); return; }
  try { const d = await api("/api/install-app", {}); $("#installRes").textContent = `TrackKit opened in ${d.browser || "your browser"} – click “Install TrackKit” there.`; }
  catch (e) { toast(e.message, true); }
};
$("#autostart").onchange = async (e) => {
  try { const d = await api("/api/autostart", { on: e.target.checked }); e.target.checked = d.autostart; toast(d.autostart ? "TrackKit will start in the background when you log in." : "TrackKit won't start by itself any more."); }
  catch (err) { e.target.checked = !e.target.checked; toast(err.message, true); }
};
if (location.hash === "#install-app") {
  history.replaceState(null, "", "/");
  drawInstallBox(); $("#installModal").classList.remove("hidden"); setTimeout(drawInstallBox, 1500);
}

// ============================================================================ updates
const U = { info: null };
function mdNotes(t) {
  if (!t) return "";
  let html = "", inList = false;
  for (const raw of t.split("\n")) {
    const l = raw.trim();
    if (/^[-*] /.test(l)) { if (!inList) { html += "<ul>"; inList = true; } html += `<li>${esc(l.slice(2))}</li>`; continue; }
    if (inList) { html += "</ul>"; inList = false; }
    if (!l) continue;
    html += /^#+ /.test(l) ? `<b>${esc(l.replace(/^#+ /, ""))}</b><br>` : `<p style="margin:4px 0">${esc(l)}</p>`;
  }
  return html + (inList ? "</ul>" : "");
}
function renderUpdateInfo() {
  const d = U.info;
  $("#upCurrent").textContent = S.sys.version;
  $("#upSource").textContent = S.sys.update_repo
    ? `Updates come from github.com/${S.sys.update_repo}` + (S.sys.git_copy ? " · this folder is a git clone: updating uses git pull." : "")
    : "No update source configured (update.json).";
  if (!d) return;
  $("#upLatest").textContent = d.latest || "–";
  $("#upWhen").textContent = d.published ? "(" + d.published.slice(0, 10) + ")" : "";
  $("#upMsg").className = "upmsg";
  $("#upMsg").innerHTML = d.available ? "<b>A new version is available.</b>" : "✔ You have the latest version.";
  $("#upNotes").innerHTML = d.available && d.notes ? "<b>What's new</b>" + mdNotes(d.notes) : "";
  $("#upNotes").classList.toggle("hidden", !(d.available && d.notes));
  $("#btnUpInstall").classList.toggle("hidden", !d.available);
  $("#btnUpdate").classList.toggle("hidden", !d.available);
  if (d.available) $("#btnUpdate").textContent = `⬆ Update to ${d.latest}`;
}
async function checkUpdates(force = false, quiet = true) {
  if (!quiet) { $("#upMsg").className = "upmsg"; $("#upMsg").textContent = "Checking GitHub…"; }
  try {
    const d = await api("/api/update/check?" + qs(force ? { force: 1 } : { auto: 1 }));
    if (d.skipped) return;
    U.info = d; renderUpdateInfo();
  } catch (e) { if (!quiet) { $("#upMsg").className = "upmsg err"; $("#upMsg").textContent = e.message; } }
}
function openUpdates() { renderUpdateInfo(); $("#updateModal").classList.remove("hidden"); if (!U.info) checkUpdates(true, false); }
$("#btnVersion").onclick = openUpdates; $("#btnUpdate").onclick = openUpdates;
$("#btnUpCheck").onclick = () => checkUpdates(true, false);
const STAGES = { start: "Starting…", download: "Downloading", unpack: "Unpacking", backup: "Backing up the current version",
  files: "Replacing files", libraries: "Installing libraries", git: "git pull", done: "Done" };
$("#btnUpInstall").onclick = async () => {
  try { await api("/api/update/install", {}); } catch (e) { $("#upMsg").className = "upmsg err"; $("#upMsg").textContent = e.message; return; }
  $("#btnUpInstall").classList.add("hidden"); $("#btnUpCheck").disabled = true; $("#upProgress").classList.remove("hidden");
  const t = setInterval(async () => {
    let d; try { d = await api("/api/update/progress"); } catch (_) { return; }
    const frac = d.total ? d.done / d.total : (d.stage === "done" ? 1 : 0.15);
    $("#upBar").style.width = Math.round(Math.min(frac, 1) * 100) + "%";
    $("#upStage").textContent = (STAGES[d.stage] || d.stage || "") + (d.stage === "download" && d.done ? ` · ${fmtBytes(d.done)}` : "");
    if (d.running) return;
    clearInterval(t); $("#btnUpCheck").disabled = false;
    if (d.error) { $("#upMsg").className = "upmsg err"; $("#upMsg").textContent = d.error; $("#btnUpInstall").classList.remove("hidden"); return; }
    const r = d.result || {};
    $("#upBar").style.width = "100%"; $("#upMsg").className = "upmsg";
    $("#upMsg").innerHTML = `✔ Version <b>${esc(r.installed)}</b> installed. <b>Restart TrackKit</b> to use it.` + (r.warning ? `<br><span class="small muted">${esc(r.warning)}</span>` : "");
    $("#btnUpRestart").classList.remove("hidden");
  }, 400);
};
$("#btnUpRestart").onclick = async () => {
  const old = S.sys.version;
  try { await api("/api/update/restart", {}); } catch (e) { $("#upMsg").className = "upmsg err"; $("#upMsg").textContent = e.message; return; }
  $("#upMsg").textContent = "Restarting… the window reloads by itself."; $("#btnUpRestart").disabled = true;
  let wentDown = false;
  const t = setInterval(async () => {
    try { const d = await (await fetch("/api/ping", { cache: "no-store" })).json(); if (wentDown || d.version !== old) { clearInterval(t); location.reload(); } }
    catch (_) { wentDown = true; }
  }, 1000);
};
function showJustUpdated() {
  const j = S.settings.just_updated || {};
  if (!j.version) return;
  toast(`✔ TrackKit was updated to <b>${esc(j.version)}</b> (from ${esc(j.previous || "?")}).` + (j.notes ? ` <a href="#" id="whatsNew">What's new</a>` : ""), false, 12000);
  const a = $("#whatsNew");
  if (a) a.onclick = (e) => { e.preventDefault(); openUpdates(); $("#upNotes").innerHTML = "<b>What's new in " + esc(j.version) + "</b>" + mdNotes(j.notes); $("#upNotes").classList.remove("hidden"); };
  api("/api/update/seen", {}).catch(() => {});
}

// ============================================================================ start
(async function init() {
  try { S.sys = await api("/api/state"); } catch (e) { toast("Cannot reach the TrackKit server: " + e.message, true, 10000); return; }
  if (S.sys.missing && S.sys.missing.length) {
    toast(`⚠ Not installed on this computer: ${S.sys.missing.map((m) => `<b>${esc(m.name)}</b> (for ${esc(m.for)})`).join(", ")}.<br>` +
      `Usually your Python is too new for it. Close TrackKit and start it again with <b>start.bat</b> / <b>start.command</b>: ` +
      `it installs a suitable Python and the missing libraries.`, true, 15000);
  }
  S.settings = S.sys.settings;
  $("#thr").value = S.settings.likelihood_threshold; $("#thrN").value = S.settings.likelihood_threshold;
  fillRecent(S.settings.recent_folders);
  $("#footVersion").textContent = "TrackKit " + S.sys.version;
  try { const h = localStorage.getItem("trackkit.plotH"); if (h) $("#plots").style.height = h; } catch (_) { /* */ }
  showJustUpdated(); checkUpdates(); showHome();
  const auto = new URLSearchParams(location.search).get("open");
  if (auto) openPath(auto);
})();
