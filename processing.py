"""Checking, cleaning and computing on tracking data.

The original data is never changed. Cleaning is a list of steps (the "recipe") that is applied in order
to a copy; every step reports exactly which points it changed. Each point carries a status (bit flags):

    MISSING      no position in the original file
    REMOVED      taken out by a step (likelihood, jumps, outside the frame, too far from the skeleton…)
    INTERP       filled in by interpolation
    SMOOTHED     moved by smoothing (more than 0.01 px)
    MANUAL       corrected by hand
"""
from __future__ import annotations

import ast
import math
import re

import numpy as np
from scipy import interpolate as sint
from scipy import ndimage, signal

MISSING, REMOVED, INTERP, SMOOTHED, MANUAL = 1, 2, 4, 8, 16
STATUS_NAMES = {MISSING: "missing", REMOVED: "removed", INTERP: "interpolated", SMOOTHED: "smoothed", MANUAL: "manual"}


def status_words(s: int) -> str:
    if not s:
        return "original"
    return "+".join(v for k, v in STATUS_NAMES.items() if s & k)


# ============================================================================ small tools
def runs(mask: np.ndarray):
    """Start / end (exclusive) of each run of True values."""
    m = np.concatenate([[False], np.asarray(mask, bool), [False]])
    d = np.diff(m.astype(np.int8))
    return np.flatnonzero(d == 1), np.flatnonzero(d == -1)


def mad(v):
    v = v[np.isfinite(v)]
    if not len(v):
        return np.nan, np.nan
    med = np.median(v)
    return med, 1.4826 * np.median(np.abs(v - med))


def step_lengths(x, y):
    """Distance moved from the previous frame (NaN where either is missing). Shape like x."""
    d = np.full(x.shape, np.nan)
    d[1:] = np.hypot(np.diff(x, axis=0), np.diff(y, axis=0))
    return d


def nan_median_filter(v: np.ndarray, w: int) -> np.ndarray:
    """Running median (window w frames, centred). Missing values are bridged linearly first, so the
    median of a point next to a gap uses its neighbours; the result is missing where v is missing."""
    w = max(1, int(w) | 1)
    ok = np.isfinite(v)
    if w == 1 or ok.sum() < 2:
        return v.copy()
    f = v if ok.all() else np.interp(np.arange(len(v)), np.flatnonzero(ok), v[ok])
    out = ndimage.median_filter(f, size=w, mode="nearest")
    out[~ok] = np.nan
    return out


def _sel(names, tracks):
    """Track indices a step works on: 'all' (or empty) = every track; else names of bodyparts or tracks."""
    if not names or names == "all":
        return list(range(len(tracks)))
    want = set(names)
    out = []
    for t, n in enumerate(tracks):
        bp = n.split("/")[-1]
        if n in want or bp in want:
            out.append(t)
    return out


# ============================================================================ the steps
STEP_INFO = {
    "likelihood": "Remove points the tracker itself was unsure about (likelihood below the threshold).",
    "jumps": "Remove sudden jumps: points that are far from the running median of their own trajectory.",
    "speed": "Remove points that move faster than physically possible from one frame to the next.",
    "bounds": "Remove points outside the video frame (or outside a box you choose).",
    "skeleton": "Remove points that make a body segment much longer or shorter than usual.",
    "interpolate": "Fill short gaps (missing or removed points) from the points before and after.",
    "smooth": "Reduce jitter: replace each point by a smoothed version of its trajectory.",
    "swap": "Swap two animals' identities in a range of frames (fixes identity switches).",
}

DEFAULTS = {
    "likelihood": {"threshold": 0.6},
    "jumps": {"window": 7, "max_dist": 25.0},
    "speed": {"max_speed": 40.0, "reset_after": 10},
    "bounds": {"use_video": True, "x0": 0, "y0": 0, "x1": 0, "y1": 0},
    "skeleton": {"k": 6.0, "min_tol": 10.0},
    "interpolate": {"method": "linear", "max_gap": 10},
    "smooth": {"method": "savgol", "window": 7, "order": 2, "sigma": 1.5},
    "swap": {"a": "", "b": "", "start": 0, "end": 0},
}


def apply_step(step: dict, X, Y, P, S, ctx) -> dict:
    """Apply one step in place. Returns a report {changed, per_track, text}."""
    kind = step["type"]
    prm = {**DEFAULTS.get(kind, {}), **(step.get("params") or {})}
    tracks = ctx["tracks"]
    sel = _sel(step.get("tracks"), tracks)
    n, T = X.shape
    per = np.zeros(T, np.int64)

    if kind == "likelihood":
        thr = float(prm["threshold"])
        for t in sel:
            m = np.isfinite(P[:, t]) & (P[:, t] < thr) & np.isfinite(X[:, t])
            X[m, t] = np.nan; Y[m, t] = np.nan; S[m, t] |= REMOVED; per[t] = m.sum()
        txt = f"points with likelihood below {thr:g} removed"

    elif kind == "jumps":
        w, md = int(prm["window"]), float(prm["max_dist"])
        for t in sel:
            mx, my = nan_median_filter(X[:, t], w), nan_median_filter(Y[:, t], w)
            dev = np.hypot(X[:, t] - mx, Y[:, t] - my)
            m = np.isfinite(dev) & (dev > md)
            X[m, t] = np.nan; Y[m, t] = np.nan; S[m, t] |= REMOVED; per[t] = m.sum()
        txt = f"points more than {md:g} px from the running median ({w} frames) removed"

    elif kind == "speed":
        vmax, reset = float(prm["max_speed"]), int(prm["reset_after"])
        for t in sel:
            x, y = X[:, t], Y[:, t]
            ok = np.flatnonzero(np.isfinite(x))
            if len(ok) < 2:
                continue
            xs, ys = x[ok], y[ok]
            st = np.hypot(np.diff(xs), np.diff(ys)) > vmax * np.diff(ok)
            if not st.any():
                continue                          # nothing too fast: no need to walk through the track
            bad = []
            xl, yl, ol = xs.tolist(), ys.tolist(), ok.tolist()
            lx, ly, lf = xl[0], yl[0], ol[0]
            first = int(np.argmax(st))            # everything before the first violation is fine
            lx, ly, lf = xl[first], yl[first], ol[first]
            for k in range(first + 1, len(ol)):
                i = ol[k]
                gap = i - lf
                if gap <= reset and math.hypot(xl[k] - lx, yl[k] - ly) > vmax * gap:
                    bad.append(i)
                else:
                    lx, ly, lf = xl[k], yl[k], i
            if bad:
                bad = np.array(bad)
                X[bad, t] = np.nan; Y[bad, t] = np.nan; S[bad, t] |= REMOVED; per[t] = len(bad)
        txt = f"points moving faster than {vmax:g} px/frame (from the last good point) removed"

    elif kind == "bounds":
        if prm.get("use_video", True) and ctx.get("size"):
            x0, y0, (x1, y1) = 0, 0, ctx["size"]
        else:
            x0, y0, x1, y1 = (float(prm[k]) for k in ("x0", "y0", "x1", "y1"))
        if x1 <= x0 or y1 <= y0:
            return {"changed": 0, "per_track": per.tolist(), "text": "no frame size known – nothing done",
                    "warning": "Set the box (or add the video) to use this step."}
        for t in sel:
            with np.errstate(invalid="ignore"):
                m = np.isfinite(X[:, t]) & ((X[:, t] < x0) | (X[:, t] > x1) | (Y[:, t] < y0) | (Y[:, t] > y1))
            X[m, t] = np.nan; Y[m, t] = np.nan; S[m, t] |= REMOVED; per[t] = m.sum()
        txt = f"points outside x {x0:g}–{x1:g}, y {y0:g}–{y1:g} removed"

    elif kind == "skeleton":
        k, tol = float(prm["k"]), float(prm["min_tol"])
        edges = ctx.get("edges") or []
        if not edges:
            return {"changed": 0, "per_track": per.tolist(), "text": "no skeleton defined – nothing done",
                    "warning": "Define the skeleton in the Display tab first."}
        sel_set = set(sel)
        for a, b in edges:
            if a not in sel_set and b not in sel_set:
                continue
            L = np.hypot(X[:, a] - X[:, b], Y[:, a] - Y[:, b])
            med, s = mad(L)
            if not np.isfinite(med):
                continue
            with np.errstate(invalid="ignore"):
                m = np.abs(L - med) > max(k * s, tol)
            if not m.any():
                continue
            pa, pb = P[:, a], P[:, b]
            drop_a = m & ~(np.nan_to_num(pa, nan=1) > np.nan_to_num(pb, nan=1))   # the less sure point goes
            drop_b = m & ~drop_a
            for t, mm in ((a, drop_a), (b, drop_b)):
                if t in sel_set and mm.any():
                    X[mm, t] = np.nan; Y[mm, t] = np.nan; S[mm, t] |= REMOVED; per[t] += mm.sum()
        txt = f"segment lengths more than {k:g}× their usual spread (at least {tol:g} px) from normal: the less sure point removed"

    elif kind == "interpolate":
        method, gap = prm["method"], int(prm["max_gap"])
        for t in sel:
            x, y = X[:, t], Y[:, t]
            miss = ~np.isfinite(x)
            if not miss.any():
                continue
            ok = np.flatnonzero(~miss)
            if len(ok) < 2:
                continue
            s0, s1 = runs(miss)
            fill = np.zeros(n, bool)
            for a, b in zip(s0, s1):
                if a > 0 and b < n and (b - a) <= gap:
                    fill[a:b] = True
            if not fill.any():
                continue
            idx = np.flatnonzero(fill)
            for arr in (x, y):
                if method == "linear" or len(ok) < 4:
                    arr[idx] = np.interp(idx, ok, arr[ok])
                elif method == "pchip":
                    arr[idx] = sint.PchipInterpolator(ok, arr[ok], extrapolate=False)(idx)
                elif method == "cubic":
                    arr[idx] = sint.CubicSpline(ok, arr[ok], extrapolate=False)(idx)
                elif method == "nearest":
                    arr[idx] = sint.interp1d(ok, arr[ok], kind="nearest", bounds_error=False)(idx)
            done = idx[np.isfinite(x[idx])]
            S[done, t] |= INTERP
            per[t] = len(done)
        txt = f"gaps of up to {gap} frames filled ({method})"

    elif kind == "smooth":
        method, w = prm["method"], max(3, int(prm["window"]) | 1)
        order, sigma = int(prm["order"]), float(prm["sigma"])
        for t in sel:
            for_t = 0
            ok = np.isfinite(X[:, t])
            s0, s1 = runs(ok)
            newx, newy = X[:, t].copy(), Y[:, t].copy()
            for a, b in zip(s0, s1):
                L = b - a
                if L < 3:
                    continue
                for src, dst in ((X[a:b, t], newx), (Y[a:b, t], newy)):
                    if method == "median":
                        ww = min(w, L if L % 2 else L - 1)
                        dst[a:b] = signal.medfilt(src, ww) if ww >= 3 else src
                        # medfilt pads with zeros: keep the ends as they are
                        h = ww // 2
                        dst[a:a + h] = src[:h]; dst[b - h:b] = src[L - h:]
                    elif method == "savgol":
                        ww = min(w, L if L % 2 else L - 1)
                        if ww > order:
                            dst[a:b] = signal.savgol_filter(src, ww, min(order, ww - 1), mode="interp")
                    elif method == "gaussian":
                        dst[a:b] = ndimage.gaussian_filter1d(src, sigma, mode="nearest")
                    elif method == "mean":
                        ww = min(w, L)
                        dst[a:b] = ndimage.uniform_filter1d(src, ww, mode="nearest")
            moved = ok & (np.hypot(newx - X[:, t], newy - Y[:, t]) > 0.01)
            X[:, t], Y[:, t] = newx, newy
            S[moved, t] |= SMOOTHED
            for_t = moved.sum()
            per[t] = for_t
        desc = {"median": f"running median of {w} frames", "savgol": f"Savitzky–Golay, {w} frames, order {order}",
                "gaussian": f"Gaussian, sigma {sigma:g} frames", "mean": f"running mean of {w} frames"}[method]
        txt = f"smoothed ({desc}); gaps are not bridged"

    elif kind == "swap":
        inds = ctx["individuals"]
        nb = len(ctx["bodyparts"])
        a, b = prm["a"], prm["b"]
        s, e = max(0, int(prm["start"])), min(n - 1, int(prm["end"]))
        if a not in inds or b not in inds or a == b or e < s:
            return {"changed": 0, "per_track": per.tolist(), "text": "choose two animals and the frames",
                    "warning": "Nothing swapped."}
        ia, ib = inds.index(a), inds.index(b)
        for k in range(nb):
            ta, tb = ia * nb + k, ib * nb + k
            for arr in (X, Y, P, S):
                tmp = arr[s:e + 1, ta].copy(); arr[s:e + 1, ta] = arr[s:e + 1, tb]; arr[s:e + 1, tb] = tmp
            per[ta] = per[tb] = e - s + 1
        txt = f"{a} and {b} swapped in frames {s}–{e}"
    else:
        return {"changed": 0, "per_track": per.tolist(), "text": f"unknown step {kind}"}
    return {"changed": int(per.sum()), "per_track": per.tolist(), "text": txt}


def apply_manual(edits: list, X, Y, P, S, X0, Y0) -> int:
    """Hand corrections, applied last. Each: {frame, track, action: move|delete|restore, x, y}."""
    n, T = X.shape
    c = 0
    for e in edits or []:
        i, t = int(e.get("row", -1)), int(e.get("track", -1))
        if not (0 <= i < n and 0 <= t < T):
            continue
        act = e.get("action", "move")
        if act == "move":
            X[i, t], Y[i, t] = float(e["x"]), float(e["y"]); S[i, t] = (S[i, t] & MISSING) | MANUAL
        elif act == "delete":
            X[i, t] = Y[i, t] = np.nan; S[i, t] = (S[i, t] & MISSING) | REMOVED | MANUAL
        elif act == "restore":
            X[i, t], Y[i, t] = X0[i, t], Y0[i, t]; S[i, t] = S[i, t] & MISSING
        c += 1
    return c


def run_pipeline(raw: dict, steps: list, manual: list, ctx: dict) -> dict:
    """raw: {x, y, p} arrays (frames, tracks). Returns cleaned x, y, p, status and one report per step."""
    X0, Y0, P0 = raw["x"], raw["y"], raw["p"]
    X, Y, P = X0.copy(), Y0.copy(), P0.copy()
    S = np.where(np.isfinite(X0) & np.isfinite(Y0), 0, MISSING).astype(np.uint8)
    reports = []
    for st in steps:
        if not st.get("on", True):
            reports.append({"id": st.get("id"), "off": True, "changed": 0, "text": "switched off"})
            continue
        r = apply_step(st, X, Y, P, S, ctx)
        r["id"] = st.get("id")
        reports.append(r)
    nman = apply_manual(manual, X, Y, P, S, X0, Y0)
    return {"x": X, "y": Y, "p": P, "s": S, "reports": reports, "manual": nman}


def likelihood_for_export(P, S, policy: str):
    """'keep' = original likelihood everywhere; 'mark' = removed points 0, interpolated / corrected 1."""
    if policy == "keep":
        return P
    out = P.copy()
    rem = (S & REMOVED) > 0
    good = ((S & (INTERP | MANUAL)) > 0) & ~rem
    out[rem] = 0.0
    out[good] = 1.0
    return out


# ============================================================================ checking (problems)
def check(X, Y, P, tracks, thr=0.6, jump=None, edges=None, fps=None) -> dict:
    """Quality of each track + a list of problems (low likelihood, jumps, gaps, odd segment lengths).
    jump: px/frame; None = automatic (from the data: much faster than the track usually moves)."""
    n, T = X.shape
    rows, events = [], []
    perframe = np.zeros(n, np.uint16)
    D = step_lengths(X, Y)
    for t in range(T):
        x, p, d = X[:, t], P[:, t], D[:, t]
        miss = ~np.isfinite(x)
        low = np.isfinite(p) & (p < thr) & ~miss
        med, s = mad(d)
        auto = float(med + 12 * s) if np.isfinite(med) else np.nan
        if np.isfinite(auto):
            auto = max(auto, 5.0)
        jt = float(jump) if jump else auto
        with np.errstate(invalid="ignore"):
            jm = np.isfinite(d) & (d > jt) if np.isfinite(jt) else np.zeros(n, bool)
        gs, ge = runs(miss | low)
        longest = int((ge - gs).max()) if len(gs) else 0
        rows.append({
            "track": tracks[t],
            "missing": float(miss.mean()) if n else 0.0,
            "low": float(low.mean()) if n else 0.0,
            "mean_p": float(np.nanmean(p)) if np.isfinite(p).any() else None,
            "jumps": int(jm.sum()),
            "jump_thr": jt if np.isfinite(jt) else None,
            "typical_step": float(med) if np.isfinite(med) else None,
            "p95_step": float(np.nanpercentile(d, 95)) if np.isfinite(d).any() else None,
            "longest_gap": longest,
            "longest_gap_s": longest / fps if fps else None,
        })
        bad = miss | low | jm
        perframe += bad
        for a, b in zip(gs, ge):
            if b - a >= 3:
                events.append({"type": "gap", "track": t, "start": int(a), "end": int(b - 1),
                               "text": f"{b - a} frames missing or unsure"})
        for i in np.flatnonzero(jm):
            events.append({"type": "jump", "track": t, "start": int(i), "end": int(i),
                           "text": f"jump of {d[i]:.0f} px in one frame (usual: {med:.1f})"})
    for a, b in (edges or []):
        L = np.hypot(X[:, a] - X[:, b], Y[:, a] - Y[:, b])
        med, s = mad(L)
        if not np.isfinite(med):
            continue
        with np.errstate(invalid="ignore"):
            m = np.abs(L - med) > max(6 * s, 10)
        s0, s1 = runs(m)
        for a0, b0 in zip(s0, s1):
            events.append({"type": "length", "track": a, "track2": b, "start": int(a0), "end": int(b0 - 1),
                           "text": f"{tracks[a]}–{tracks[b]} length {np.nanmax(L[a0:b0]):.0f} px (usual {med:.0f})"})
        perframe += m
    events.sort(key=lambda e: (e["start"], e["track"]))
    total = len(events)
    tot_missing = float(np.mean([r["missing"] for r in rows])) if rows else 0
    tot_low = float(np.mean([r["low"] for r in rows])) if rows else 0
    score = max(0.0, 1 - tot_missing - tot_low - min(0.3, sum(r["jumps"] for r in rows) / max(1, n * T) * 20))
    return {"tracks": rows, "events": events[:20000], "n_events": total, "perframe": perframe,
            "score": score, "threshold": thr}


def suggest(rows: list, has_p: bool, thr: float, fps: float | None) -> list:
    """A sensible starting recipe from the quality check. Every step stays editable."""
    steps = []
    if has_p:
        steps.append({"type": "likelihood", "params": {"threshold": thr}})
    steps_typ = [r["p95_step"] for r in rows if r.get("p95_step")]
    jump = float(np.median(steps_typ)) * 4 if steps_typ else 25
    steps.append({"type": "jumps", "params": {"window": 7, "max_dist": round(max(jump, 8), 1)}})
    gap = int(round((fps or 30) / 3))
    steps.append({"type": "interpolate", "params": {"method": "linear", "max_gap": max(3, gap)}})
    steps.append({"type": "smooth", "params": {"method": "savgol", "window": 5 if (fps or 30) < 40 else 7, "order": 2}})
    return steps


# ============================================================================ variables
VAR_INFO = {
    "speed": "How fast a point moves (distance per second; per frame if the frame rate is unknown).",
    "accel": "How fast the speed changes.",
    "distance": "Distance between two points in every frame.",
    "distance_fixed": "Distance of a point from a fixed place (x, y).",
    "angle": "Direction of the line from point A to point B (0° = to the right, 90° = up).",
    "joint": "Angle at point B between A–B and B–C (0–180°).",
    "angvel": "How fast the direction A→B turns (degrees per second).",
    "centroid": "A new point in the middle of several points (e.g. body centre). Can be used in other variables and is shown on the video.",
    "travelled": "Total distance travelled by a point since the first frame.",
    "zone": "1 when a point is inside a zone (rectangle or circle), 0 outside.",
    "formula": "Your own formula from other variables and coordinates (e.g. nose_x - tailbase_x).",
}
SAFE_FUNCS = {
    "abs": np.abs, "sqrt": np.sqrt, "sin": np.sin, "cos": np.cos, "tan": np.tan, "arctan2": np.arctan2,
    "atan2": np.arctan2, "degrees": np.degrees, "radians": np.radians, "log": np.log, "exp": np.exp,
    "minimum": np.minimum, "maximum": np.maximum, "where": np.where, "clip": np.clip, "hypot": np.hypot,
    "mean": np.nanmean, "median": np.nanmedian, "std": np.nanstd, "round": np.round, "sign": np.sign,
    "isnan": np.isnan, "unwrap": lambda a: np.unwrap(np.nan_to_num(a)),
    "diff": lambda a: np.concatenate([[np.nan], np.diff(a)]),
    "gradient": lambda a: np.gradient(a) if len(a) > 1 else a * np.nan,
    "smooth": lambda a, w=5: ndimage.uniform_filter1d(np.nan_to_num(a), max(1, int(w))) * np.where(np.isfinite(a), 1, np.nan),
    "pi": math.pi,
}
_ALLOWED = (ast.Expression, ast.BinOp, ast.UnaryOp, ast.Compare, ast.BoolOp, ast.Call, ast.Name, ast.Load,
            ast.Constant, ast.Add, ast.Sub, ast.Mult, ast.Div, ast.Pow, ast.Mod, ast.FloorDiv, ast.USub, ast.UAdd,
            ast.Gt, ast.Lt, ast.GtE, ast.LtE, ast.Eq, ast.NotEq, ast.And, ast.Or, ast.BitAnd, ast.BitOr, ast.Invert,
            ast.IfExp, ast.keyword)


def safe_eval(expr: str, names: dict):
    tree = ast.parse(expr, mode="eval")
    for node in ast.walk(tree):
        if not isinstance(node, _ALLOWED):
            raise ValueError(f"'{type(node).__name__}' is not allowed in a formula")
        if isinstance(node, ast.Call) and not (isinstance(node.func, ast.Name) and node.func.id in SAFE_FUNCS):
            raise ValueError("only these functions can be used: " + ", ".join(k for k in SAFE_FUNCS if k != "pi"))
        if isinstance(node, ast.Name) and node.id not in names and node.id not in SAFE_FUNCS:
            raise ValueError(f"unknown name '{node.id}'")
    env = {**SAFE_FUNCS, **names}
    with np.errstate(all="ignore"):
        return eval(compile(tree, "<formula>", "eval"), {"__builtins__": {}}, env)  # noqa: S307 - checked above


def ident(s: str) -> str:
    s = re.sub(r"\W+", "_", str(s)).strip("_")
    return ("v_" + s) if (not s or s[0].isdigit()) else s


def compute_variables(defs: list, X, Y, tracks, fps=None, scale=None, unit="px", smooth_speed=0):
    """defs in order; each may use earlier ones. Returns (values {id: array}, points {name: (x, y)}, info list).
    scale = pixels per unit (e.g. px per cm); fps converts per-frame to per-second."""
    n = X.shape[0]
    pts = {tr: (X[:, i], Y[:, i]) for i, tr in enumerate(tracks)}
    for i, tr in enumerate(tracks):            # "nose" also works for "mouse1/nose" when there is one animal
        pts.setdefault(tr.split("/")[-1], (X[:, i], Y[:, i]))
    vals, newpts, info = {}, {}, []
    per_s = fps if fps else 1.0
    tu = "s" if fps else "frame"
    k = 1.0 / scale if scale else 1.0
    du = unit if scale else "px"

    def P(name):
        if name in newpts:
            return newpts[name]
        if name in pts:
            return pts[name]
        raise ValueError(f"point '{name}' not found")

    for d in defs:
        typ, prm = d.get("type"), d.get("params") or {}
        out, units, err = None, "", None
        try:
            if typ in ("speed", "accel", "travelled"):
                x, y = P(prm["a"])
                w = int(prm.get("smooth", smooth_speed) or 0)
                if w > 1:
                    x = _nan_smooth(x, w); y = _nan_smooth(y, w)
                st = step_lengths(x[:, None], y[:, None])[:, 0] * k
                if typ == "travelled":
                    out = np.nancumsum(np.nan_to_num(st)); units = du
                else:
                    sp = st * per_s
                    if typ == "speed":
                        out, units = sp, f"{du}/{tu}"
                    else:
                        out = np.concatenate([[np.nan], np.diff(sp)]) * per_s; units = f"{du}/{tu}²"
            elif typ == "distance":
                (xa, ya), (xb, yb) = P(prm["a"]), P(prm["b"])
                out, units = np.hypot(xa - xb, ya - yb) * k, du
            elif typ == "distance_fixed":
                xa, ya = P(prm["a"])
                out, units = np.hypot(xa - float(prm.get("x", 0)), ya - float(prm.get("y", 0))) * k, du
            elif typ in ("angle", "angvel"):
                (xa, ya), (xb, yb) = P(prm["a"]), P(prm["b"])
                ang = np.degrees(np.arctan2(-(yb - ya), xb - xa))       # image y points down: flip so up = +90°
                if typ == "angle":
                    out, units = ang, "°"
                else:
                    ok = np.isfinite(ang)
                    un = ang.copy()
                    un[ok] = np.degrees(np.unwrap(np.radians(ang[ok])))
                    out = np.concatenate([[np.nan], np.diff(un)]) * per_s; units = f"°/{tu}"
            elif typ == "joint":
                (xa, ya), (xb, yb), (xc, yc) = P(prm["a"]), P(prm["b"]), P(prm["c"])
                v1 = np.stack([xa - xb, ya - yb]); v2 = np.stack([xc - xb, yc - yb])
                with np.errstate(all="ignore"):
                    cos = (v1 * v2).sum(0) / (np.hypot(*v1) * np.hypot(*v2))
                out, units = np.degrees(np.arccos(np.clip(cos, -1, 1))), "°"
            elif typ == "centroid":
                names = prm.get("points") or []
                xs = np.stack([P(nm)[0] for nm in names]); ys = np.stack([P(nm)[1] for nm in names])
                with np.errstate(all="ignore"):
                    import warnings
                    with warnings.catch_warnings():
                        warnings.simplefilter("ignore", RuntimeWarning)
                        if prm.get("need_all"):
                            cx, cy = xs.mean(0), ys.mean(0)
                        else:
                            cx, cy = np.nanmean(xs, 0), np.nanmean(ys, 0)
                newpts[d["name"]] = (cx, cy)
                out, units = None, "point"
            elif typ == "zone":
                x, y = P(prm["a"])
                if prm.get("shape") == "circle":
                    inside = np.hypot(x - float(prm["cx"]), y - float(prm["cy"])) <= float(prm["r"])
                else:
                    inside = (x >= float(prm["x0"])) & (x <= float(prm["x1"])) & (y >= float(prm["y0"])) & (y <= float(prm["y1"]))
                out = np.where(np.isfinite(x), inside.astype(float), np.nan); units = "in zone"
            elif typ == "formula":
                names = {}
                for nm, (px, py) in list(pts.items()) + list(newpts.items()):
                    names[ident(nm) + "_x"] = px; names[ident(nm) + "_y"] = py
                for vd in defs:
                    if vd is d:
                        break
                    if vd.get("id") in vals:
                        names[ident(vd["name"])] = vals[vd["id"]]
                names["frame"] = np.arange(n, dtype=float)
                names["t"] = np.arange(n) / per_s
                r = safe_eval(str(prm.get("expr", "")), names)
                out = np.broadcast_to(np.asarray(r, dtype=float), (n,)).copy(); units = prm.get("units", "")
            else:
                err = f"unknown variable type {typ}"
        except (KeyError, ValueError, TypeError, SyntaxError, IndexError) as exc:
            err = str(exc) if not isinstance(exc, KeyError) else f"missing setting {exc}"
        if out is not None:
            vals[d["id"]] = out
        info.append({"id": d.get("id"), "name": d.get("name"), "units": units, "error": err,
                     "stats": _stats(out) if out is not None else None})
    return vals, newpts, info


def _nan_smooth(v, w):
    ok = np.isfinite(v)
    s0, s1 = runs(ok)
    out = v.copy()
    for a, b in zip(s0, s1):
        if b - a >= 3:
            out[a:b] = ndimage.uniform_filter1d(v[a:b], min(w, b - a), mode="nearest")
    return out


def _stats(v):
    f = v[np.isfinite(v)]
    if not len(f):
        return {"mean": None, "median": None, "sd": None, "min": None, "max": None, "valid": 0.0}
    return {"mean": float(f.mean()), "median": float(np.median(f)), "sd": float(f.std()), "min": float(f.min()),
            "max": float(f.max()), "valid": float(len(f) / len(v))}
