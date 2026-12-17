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
import warnings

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


def step_lengths(x, y, z=None):
    """Distance moved from the previous frame (NaN where either is missing). Shape like x. 3D when z is given."""
    d = np.full(x.shape, np.nan)
    d[1:] = np.hypot(np.diff(x, axis=0), np.diff(y, axis=0))
    if z is not None:
        d[1:] = np.hypot(d[1:], np.diff(z, axis=0))
    return d


def _dist(dx, dy, dz=None):
    return np.hypot(dx, dy) if dz is None else np.sqrt(dx * dx + dy * dy + dz * dz)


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
    "kalman": "Kalman filter + smoother: follows each point with a model of smooth motion, so it smooths, fills short gaps "
              "and can replace single wrong points – all in one step. Unsure points (low likelihood) count less.",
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
    "kalman": {"noise": 3.0, "accel": 1.0, "use_p": True, "max_gap": 10, "gate": 0.0},
}


def apply_step(step: dict, X, Y, P, S, ctx, Z=None) -> dict:
    """Apply one step in place. Returns a report {changed, per_track, text}. Z: the z coordinates of 3D data."""
    kind = step["type"]
    axes = (X, Y) if Z is None else (X, Y, Z)

    def drop(m, t):
        for A in axes:
            A[m, t] = np.nan
        S[m, t] |= REMOVED
    prm = {**DEFAULTS.get(kind, {}), **(step.get("params") or {})}
    tracks = ctx["tracks"]
    sel = _sel(step.get("tracks"), tracks)
    n, T = X.shape
    per = np.zeros(T, np.int64)

    if kind == "likelihood":
        thr = float(prm["threshold"])
        for t in sel:
            m = np.isfinite(P[:, t]) & (P[:, t] < thr) & np.isfinite(X[:, t])
            drop(m, t); per[t] = m.sum()
        txt = f"points with likelihood below {thr:g} removed"

    elif kind == "jumps":
        w, md = int(prm["window"]), float(prm["max_dist"])
        for t in sel:
            mx, my = nan_median_filter(X[:, t], w), nan_median_filter(Y[:, t], w)
            dev = _dist(X[:, t] - mx, Y[:, t] - my, None if Z is None else Z[:, t] - nan_median_filter(Z[:, t], w))
            m = np.isfinite(dev) & (dev > md)
            drop(m, t); per[t] = m.sum()
        txt = f"points more than {md:g} px from the running median ({w} frames) removed"

    elif kind == "speed":
        vmax, reset = float(prm["max_speed"]), int(prm["reset_after"])
        for t in sel:
            x, y = X[:, t], Y[:, t]
            ok = np.flatnonzero(np.isfinite(x))
            if len(ok) < 2:
                continue
            xs, ys = x[ok], y[ok]
            zs = Z[ok, t] if Z is not None else np.zeros(len(ok))
            st = _dist(np.diff(xs), np.diff(ys), np.diff(zs)) > vmax * np.diff(ok)
            if not st.any():
                continue                          # nothing too fast: no need to walk through the track
            bad = []
            xl, yl, zl, ol = xs.tolist(), ys.tolist(), zs.tolist(), ok.tolist()
            first = int(np.argmax(st))            # everything before the first violation is fine
            lx, ly, lz, lf = xl[first], yl[first], zl[first], ol[first]
            for k in range(first + 1, len(ol)):
                i = ol[k]
                gap = i - lf
                if gap <= reset and math.sqrt((xl[k] - lx) ** 2 + (yl[k] - ly) ** 2 + (zl[k] - lz) ** 2) > vmax * gap:
                    bad.append(i)
                else:
                    lx, ly, lz, lf = xl[k], yl[k], zl[k], i
            if bad:
                bad = np.array(bad)
                drop(bad, t); per[t] = len(bad)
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
            drop(m, t); per[t] = m.sum()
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
            L = _dist(X[:, a] - X[:, b], Y[:, a] - Y[:, b], None if Z is None else Z[:, a] - Z[:, b])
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
                    drop(mm, t); per[t] += mm.sum()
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
            for arr in [A[:, t] for A in axes]:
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
            new = [A[:, t].copy() for A in axes]
            for a, b in zip(s0, s1):
                L = b - a
                if L < 3:
                    continue
                for src, dst in ((A[a:b, t], nw) for A, nw in zip(axes, new)):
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
            moved = ok & (_dist(*[nw - A[:, t] for A, nw in zip(axes, new)]) > 0.01)
            for A, nw in zip(axes, new):
                A[:, t] = nw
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
            for arr in (*axes, P, S):
                tmp = arr[s:e + 1, ta].copy(); arr[s:e + 1, ta] = arr[s:e + 1, tb]; arr[s:e + 1, tb] = tmp
            per[ta] = per[tb] = e - s + 1
        txt = f"{a} and {b} swapped in frames {s}–{e}"
    elif kind == "kalman":
        noise, acc = max(1e-6, float(prm["noise"])), max(1e-9, float(prm["accel"]))
        gap, gate, use_p = int(prm["max_gap"]), float(prm.get("gate") or 0), bool(prm.get("use_p", True))
        if sel:
            res = kalman_smooth([A[:, sel] for A in axes], P[:, sel] if use_p else None, noise, acc, gate, gap)
            nrep = 0
            for j, t in enumerate(sel):
                had = np.isfinite(X[:, t])
                miss = ~had
                fill = np.zeros(n, bool)
                s0, s1 = runs(miss)
                for a, b in zip(s0, s1):
                    if a > 0 and b < n and (b - a) <= gap:
                        fill[a:b] = True
                out = res["pos"][j]                                 # list of arrays per axis
                rej = res["rejected"][:, j] & had
                use = had | fill
                moved = had & (_dist(*[o - A[:, t] for A, o in zip(axes, out)]) > 0.01)
                for A, o in zip(axes, out):
                    A[use, t] = o[use]
                S[moved & ~rej, t] |= SMOOTHED
                S[fill | rej, t] |= INTERP
                per[t] = int((moved | fill).sum())
                nrep += int(rej.sum())
        txt = (f"Kalman smoother (measurement noise {noise:g} px, movement freedom {acc:g} px/frame²"
               f"{', unsure points count less' if use_p else ''}); gaps up to {gap} frames filled"
               + (f"; {nrep} outliers (> {gate:g} σ) replaced" if gate > 0 else ""))
    else:
        return {"changed": 0, "per_track": per.tolist(), "text": f"unknown step {kind}"}
    return {"changed": int(per.sum()), "per_track": per.tolist(), "text": txt}


def kalman_smooth(axes, P, noise, accel, gate=0.0, max_gap=10):
    """Kalman smoothing of long recordings, fast: the recording is cut into overlapping pieces that are all filtered
    at the same time (the filter forgets the past within a few dozen frames, so the overlap makes the result the same
    as one pass in practice). See _kalman for the filter itself."""
    n = axes[0].shape[0]
    L, W = 2000, max(300, 2 * int(max_gap) + 150)
    if n <= 2 * (L + W):
        return _kalman(axes, P, noise, accel, gate)
    K = axes[0].shape[1]
    starts = list(range(0, n, L))
    nc = len(starts)
    span = L + 2 * W

    def cut(A, fill):
        pad = np.full((W, K), fill)
        Ap = np.concatenate([pad, A, np.full((L * nc - n + W, K), fill)], axis=0)
        return np.concatenate([Ap[s0:s0 + span] for s0 in starts], axis=1)        # span, K * nc
    res = _kalman([cut(A, np.nan) for A in axes], cut(P, np.nan) if P is not None else None, noise, accel, gate)
    D = len(axes)
    pos = [[np.empty(n) for _ in range(D)] for _ in range(K)]
    rej = np.zeros((n, K), bool)
    for ci, s0 in enumerate(starts):
        e0 = min(n, s0 + L)
        for j in range(K):
            col = ci * K + j
            for d in range(D):
                pos[j][d][s0:e0] = res["pos"][col][d][W:W + e0 - s0]
            rej[s0:e0, j] = res["rejected"][W:W + e0 - s0, col]
    return {"pos": pos, "rejected": rej}


def _kalman(axes, P, noise, accel, gate=0.0):
    """Constant-velocity Kalman filter + Rauch–Tung–Striebel smoother, for many tracks at once.
    axes: list (one per axis) of arrays (frames, K). P: likelihood (frames, K) or None. noise: measurement
    noise (px, standard deviation); accel: random acceleration (px/frame², standard deviation).
    Returns {"pos": [[axis arrays] per track], "rejected": (frames, K) bool}."""
    Zs = np.stack(axes, axis=2)                              # n, K, D
    n, K, D = Zs.shape
    ok = np.isfinite(Zs).all(axis=2)
    R = np.full((n, K), noise * noise)
    if P is not None:
        pp = np.where(np.isfinite(P), np.clip(P, 0.05, 1.0), 1.0)
        R = R / pp
    q = accel * accel
    q00, q01, q11 = q / 4, q / 2, q
    pos = np.zeros((K, D)); vel = np.zeros((K, D))
    a = np.full(K, 1e10); b = np.zeros(K); c = np.full(K, 1e6)
    nupd = np.zeros(K, np.int64)
    fp = np.empty((n, K, D)); fv = np.empty((n, K, D))
    fa = np.empty((n, K)); fb = np.empty((n, K)); fc = np.empty((n, K))
    rej = np.zeros((n, K), bool)
    Zf = np.where(ok[:, :, None], Zs, 0.0)
    for i in range(n):
        if i:
            pos = pos + vel
            a, b, c = a + 2 * b + c + q00, b + c + q01, c + q11
        m = ok[i]
        if m.any():
            Sv = a + R[i]
            innov = Zf[i] - pos
            if gate > 0:
                d2 = (innov * innov).sum(1) / Sv / D
                bad = m & (nupd >= 3) & (d2 > gate * gate)
                if bad.any():
                    rej[i] = bad
                    m = m & ~bad
            k0 = np.where(m, a / Sv, 0.0); k1 = np.where(m, b / Sv, 0.0)
            pos = pos + k0[:, None] * innov
            vel = vel + k1[:, None] * innov
            a, b, c = a - k0 * a, b - k0 * b, c - k1 * b
            nupd += m
        fp[i] = pos; fv[i] = vel; fa[i] = a; fb[i] = b; fc[i] = c
    sp, sv = fp[-1].copy(), fv[-1].copy()
    outp = np.empty((n, K, D)); outp[-1] = sp
    for i in range(n - 2, -1, -1):
        A_, B_, C_ = fa[i], fb[i], fc[i]
        pa, pb, pc = A_ + 2 * B_ + C_ + q00, B_ + C_ + q01, C_ + q11      # predicted covariance of i+1
        det = pa * pc - pb * pb
        det = np.where(det > 1e-300, det, 1e-300)
        ia, ib, ic = pc / det, -pb / det, pa / det
        g00, g01 = (A_ + B_) * ia + B_ * ib, (A_ + B_) * ib + B_ * ic       # gain = P F' inv(Ppred)
        g10, g11 = (B_ + C_) * ia + C_ * ib, (B_ + C_) * ib + C_ * ic
        dp = sp - (fp[i] + fv[i]); dv = sv - fv[i]
        sp = fp[i] + g00[:, None] * dp + g01[:, None] * dv
        sv = fv[i] + g10[:, None] * dp + g11[:, None] * dv
        outp[i] = sp
    return {"pos": [[outp[:, j, d] for d in range(D)] for j in range(K)], "rejected": rej}


def apply_manual(edits: list, X, Y, P, S, X0, Y0, Z=None, Z0=None) -> int:
    """Hand corrections, applied last. Each: {row, track, action: move|delete|restore, x, y[, plane]}.
    For 3D data a move is made in a view (plane "xy", "xz" or "yz"): x / y of the edit are those two axes."""
    n, T = X.shape
    c = 0
    ax = {"x": X, "y": Y, "z": Z}
    for e in edits or []:
        i, t = int(e.get("row", -1)), int(e.get("track", -1))
        if not (0 <= i < n and 0 <= t < T):
            continue
        act = e.get("action", "move")
        if act == "move":
            pl = e.get("plane") or "xy"
            if Z is None:
                pl = "xy"
            A, B = ax[pl[0]], ax[pl[1]]
            if A is None or B is None:
                continue
            if Z is not None and not np.isfinite(X[i, t]):        # a new 3D point: the third axis from the neighbours
                for C in (X, Y, Z):
                    if C is not A and C is not B:
                        ok = np.flatnonzero(np.isfinite(C[:, t]))
                        C[i, t] = np.interp(i, ok, C[ok, t]) if len(ok) else 0.0
            A[i, t], B[i, t] = float(e["x"]), float(e["y"]); S[i, t] = (S[i, t] & MISSING) | MANUAL
        elif act == "delete":
            X[i, t] = Y[i, t] = np.nan
            if Z is not None:
                Z[i, t] = np.nan
            S[i, t] = (S[i, t] & MISSING) | REMOVED | MANUAL
        elif act == "restore":
            X[i, t], Y[i, t] = X0[i, t], Y0[i, t]; S[i, t] = S[i, t] & MISSING
            if Z is not None:
                Z[i, t] = Z0[i, t]
        c += 1
    return c


def _step_effect(Xb, Yb, Zb, Sb, X, Y, Z, S) -> dict:
    """What one step did, in numbers: how far it moved points (that exist before and after), how many it
    removed and how many it filled, and where it moved a point the most."""
    with np.errstate(invalid="ignore"):
        d = _dist(X - Xb, Y - Yb, None if Z is None else Z - Zb)
    both = np.isfinite(d)
    moved = both & (d > 1e-6)
    out = {"moved": int(moved.sum()),
           "removed": int((np.isfinite(Xb) & ~np.isfinite(X)).sum()),
           "filled": int((~np.isfinite(Xb) & np.isfinite(X)).sum())}
    if out["moved"]:
        dm = np.where(moved, d, 0.0)
        k = int(np.argmax(dm))
        out.update(mean_move=float(d[moved].mean()), max_move=float(dm.flat[k]),
                   max_frame=int(k // X.shape[1]), max_track=int(k % X.shape[1]))
    else:
        out.update(mean_move=0.0, max_move=0.0)
    return out


def run_pipeline(raw: dict, steps: list, manual: list, ctx: dict, stop_after: str | None = None) -> dict:
    """raw: {x, y, p} arrays (frames, tracks). Returns cleaned x, y, p, status and one report per step.
    stop_after: a step id – stop right after that step (no later steps, no hand corrections) and also return the
    data just before it ("before"): used to compare what one step does."""
    X0, Y0, P0, Z0 = raw["x"], raw["y"], raw["p"], raw.get("z")
    X, Y, P = X0.copy(), Y0.copy(), P0.copy()
    Z = Z0.copy() if Z0 is not None else None
    S = np.where(np.isfinite(X0) & np.isfinite(Y0), 0, MISSING).astype(np.uint8)
    reports = []
    before = None
    for st in steps:
        if not st.get("on", True):
            reports.append({"id": st.get("id"), "off": True, "changed": 0, "text": "switched off"})
            if stop_after and st.get("id") == stop_after:
                before = {"x": X.copy(), "y": Y.copy(), "z": None if Z is None else Z.copy(), "p": P.copy(), "s": S.copy()}
                break
            continue
        Xb, Yb, Sb = X.copy(), Y.copy(), S.copy()
        Zb = None if Z is None else Z.copy()
        Pb = P.copy() if stop_after else None
        r = apply_step(st, X, Y, P, S, ctx, Z)
        r["id"] = st.get("id")
        r.update(_step_effect(Xb, Yb, Zb, Sb, X, Y, Z, S))
        reports.append(r)
        if stop_after and st.get("id") == stop_after:
            before = {"x": Xb, "y": Yb, "z": Zb, "p": Pb, "s": Sb}
            break
    if stop_after:
        return {"x": X, "y": Y, "z": Z, "p": P, "s": S, "reports": reports, "manual": 0, "before": before}
    nman = apply_manual(manual, X, Y, P, S, X0, Y0, Z, Z0)
    return {"x": X, "y": Y, "z": Z, "p": P, "s": S, "reports": reports, "manual": nman}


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
def check(X, Y, P, tracks, thr=0.6, jump=None, edges=None, fps=None, Z=None) -> dict:
    """Quality of each track + a list of problems (low likelihood, jumps, gaps, odd segment lengths).
    jump: px/frame; None = automatic (from the data: much faster than the track usually moves)."""
    n, T = X.shape
    rows, events = [], []
    perframe = np.zeros(n, np.uint16)
    D = step_lengths(X, Y, Z)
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
        L = _dist(X[:, a] - X[:, b], Y[:, a] - Y[:, b], None if Z is None else Z[:, a] - Z[:, b])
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


# ============================================================================ diagnosis (plain words + what to do)
def _names(items, k=4):
    items = list(items)
    more = len(items) - k
    return ", ".join(items[:k]) + (f" and {more} more" if more > 0 else "")


def find_swaps(X, Y, individuals, bodyparts, min_ratio=0.5):
    """Frames where two animals seem to swap identities: each animal's centre lands right where the OTHER one was
    in the previous frame, and much farther from where it was itself. Returns [{frame, a, b, score}]."""
    nb, ni = len(bodyparts), len(individuals)
    if ni < 2 or not nb:
        return []
    n = X.shape[0]
    with np.errstate(all="ignore"), warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        cx = np.stack([np.nanmean(X[:, i * nb:(i + 1) * nb], axis=1) for i in range(ni)], axis=1)
        cy = np.stack([np.nanmean(Y[:, i * nb:(i + 1) * nb], axis=1) for i in range(ni)], axis=1)
    out = []
    if n < 3:
        return out
    with np.errstate(invalid="ignore"):
        step = np.hypot(np.diff(cx, axis=0), np.diff(cy, axis=0))
    typ = np.nanmedian(step) if np.isfinite(step).any() else np.nan
    if not np.isfinite(typ):
        return out
    for a in range(ni):
        for b in range(a + 1, ni):
            with np.errstate(invalid="ignore"):
                same = np.hypot(cx[1:, a] - cx[:-1, a], cy[1:, a] - cy[:-1, a]) + np.hypot(cx[1:, b] - cx[:-1, b], cy[1:, b] - cy[:-1, b])
                cross = np.hypot(cx[1:, a] - cx[:-1, b], cy[1:, a] - cy[:-1, b]) + np.hypot(cx[1:, b] - cx[:-1, a], cy[1:, b] - cy[:-1, a])
                sep = np.hypot(cx[:-1, a] - cx[:-1, b], cy[:-1, a] - cy[:-1, b])
                m = np.isfinite(same) & np.isfinite(cross) & (cross < min_ratio * same) & (same > max(8 * typ, 10)) & (sep > 4 * typ)
            for i in np.flatnonzero(m):
                out.append({"frame": int(i + 1), "a": individuals[a], "b": individuals[b],
                            "score": float(same[i] / max(cross[i], 1e-6))})
    out.sort(key=lambda e: e["frame"])
    return out[:500]


def diagnose(q: dict, X, Y, P, tracks, individuals, bodyparts, has_p: bool, thr: float, fps, size=None, edges=None,
             Z=None, steps=None) -> dict:
    """What looks wrong with the tracking, in plain words, each with why it matters and what to do – usually a
    step to add with one click. q: the result of check() on the original data. steps: the current recipe (to say
    what is already taken care of)."""
    n, T = X.shape
    have = {st.get("type") for st in (steps or []) if st.get("on", True)}
    rows = q["tracks"]
    F = []

    def add(level, key, title, detail, why="", fix=None, frame=None, tracks_=None):
        F.append({"level": level, "key": key, "title": title, "detail": detail, "why": why, "fix": fix,
                  "frame": frame, "tracks": tracks_ or [], "done": bool(fix and all(s["type"] in have for s in fix["steps"]))})

    def first_event(kind, ts=None):
        for e in q["events"]:
            if e["type"] == kind and (ts is None or e["track"] in ts):
                return e["start"]
        return None
    gap_default = max(3, int(round((fps or 30) / 3)))

    # 1) unsure points (low likelihood)
    if has_p:
        low = sorted(((r["low"], k) for k, r in enumerate(rows) if r["low"] > 0.05), reverse=True)
        lost = [k for v, k in low if v > 0.5]
        if low:
            lvl = "bad" if lost or np.mean([r["low"] for r in rows]) > 0.25 else "warn"
            add(lvl, "low", f"Unsure points: {len(low)} of {T} points are often below likelihood {thr:g}",
                "Most unsure: " + _names([f"{tracks[k]} {v:.0%}" for v, k in low]) + ".",
                "The tracker itself is not sure where these points are – their positions are often wrong. Remove them "
                "and fill the short gaps from the frames around.",
                {"label": "Add: likelihood filter + fill short gaps",
                 "steps": [{"type": "likelihood", "params": {"threshold": thr}},
                           {"type": "interpolate", "params": {"method": "linear", "max_gap": gap_default}}]},
                first_event("gap", {k for _, k in low}), [tracks[k] for _, k in low])
        if lost:
            add("bad", "lost", f"Almost never found: {_names([tracks[k] for k in lost])}",
                "These points are unsure in more than half of the frames.",
                "Cleaning can't invent them. Don't base results on them, or improve the tracking model: label more "
                "frames where they are hard to see (TrackKit's ④ Save → frames for DeepLabCut picks such frames).",
                None, first_event("gap", set(lost)), [tracks[k] for k in lost])
    else:
        add("info", "nop", "This file has no likelihood",
            "The tracker did not say how sure it was, so unsure points can only be found by their movement.",
            "Jumps, the skeleton check and the speed limit do the work here.")

    # 2) missing points
    miss = sorted(((r["missing"], k) for k, r in enumerate(rows) if r["missing"] > 0.05), reverse=True)
    if miss:
        add("warn" if max(v for v, _ in miss) < 0.3 else "bad", "missing",
            f"Missing positions: {len(miss)} point{'s' if len(miss) > 1 else ''} without a position in many frames",
            "Most missing: " + _names([f"{tracks[k]} {v:.0%}" for v, k in miss]) + ".",
            "Short gaps can be filled from the frames before and after; long gaps should stay empty.",
            {"label": f"Add: fill gaps up to {gap_default} frames", "steps": [{"type": "interpolate", "params": {"method": "linear", "max_gap": gap_default}}]},
            first_event("gap", {k for _, k in miss}), [tracks[k] for _, k in miss])

    # 3) long gaps
    longg = [(r["longest_gap"], k) for k, r in enumerate(rows) if r["longest_gap"] > max(30, 2 * (fps or 15))]
    if longg:
        g, k = max(longg)
        add("info", "longgap", f"Long gaps: up to {g} frames" + (f" ({g / fps:.1f} s)" if fps else "") + f" in {tracks[k]}",
            f"{len(longg)} point{'s' if len(longg) > 1 else ''} have gaps longer than " + (f"{max(30, 2 * fps):.0f} frames." if fps else "30 frames."),
            "Filling such long gaps would be guessing: TrackKit leaves them empty (the interpolation only fills gaps up "
            "to the length you set). Check on the video whether the animal was hidden or out of view.")

    # 4) jumps
    jumps = sorted(((r["jumps"], k) for k, r in enumerate(rows) if r["jumps"] > 0), reverse=True)
    njump = sum(v for v, _ in jumps)
    if njump:
        typ = [r["p95_step"] for r in rows if r.get("p95_step")]
        md = round(max(float(np.median(typ)) * 4 if typ else 25, 8), 1)
        lvl = "bad" if njump > 0.01 * n * T else "warn"
        add(lvl, "jumps", f"Jumps: {njump:,} times a point leaps much farther than it normally moves",
            "Most: " + _names([f"{tracks[k]} {v:,}" for v, k in jumps]) + ".",
            "A point that jumps away for a frame or two is usually the tracker grabbing the wrong spot (another body "
            "part, the other animal, a reflection). It makes speed and distance far too high.",
            {"label": f"Add: jump filter (more than {md:g} px from its neighbours)", "steps": [{"type": "jumps", "params": {"window": 7, "max_dist": md}}]},
            first_event("jump", {k for _, k in jumps}), [tracks[k] for _, k in jumps])

    # 5) jitter (positions shake from frame to frame)
    with np.errstate(all="ignore"), warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        jit = np.abs(X[1:-1] - (X[:-2] + X[2:]) / 2) + np.abs(Y[1:-1] - (Y[:-2] + Y[2:]) / 2)
        jt = np.nanmedian(jit, axis=0) if n > 2 else np.full(T, np.nan)
        stp = np.nanmedian(step_lengths(X, Y, Z), axis=0)
    shaky = [k for k in range(T) if np.isfinite(jt[k]) and np.isfinite(stp[k]) and jt[k] > 0.8 and jt[k] > 0.6 * stp[k]]
    if shaky:
        w = 5 if (fps or 30) < 40 else 7
        add("warn", "jitter", f"Shaky positions: {len(shaky)} point{'s' if len(shaky) > 1 else ''} wobble from frame to frame",
            f"Typical wobble about {np.nanmedian(jt[shaky]):.1f} px per frame, about as much as they really move – "
            + _names([tracks[k] for k in shaky]) + ".",
            "Wobble adds fake movement: speeds and distance travelled come out too high. Light smoothing removes it "
            "and keeps real movements.",
            {"label": f"Add: smoothing (Savitzky–Golay, {w} frames)", "steps": [{"type": "smooth", "params": {"method": "savgol", "window": w, "order": 2}}]},
            None, [tracks[k] for k in shaky])

    # 6) skeleton lengths (swapped / mislabelled body parts)
    nlen = sum(1 for e in q["events"] if e["type"] == "length")
    if nlen:
        pairs = {}
        for e in q["events"]:
            if e["type"] == "length":
                key = f"{tracks[e['track']]}–{tracks[e['track2']]}"
                pairs[key] = pairs.get(key, 0) + (e["end"] - e["start"] + 1)
        top = sorted(pairs.items(), key=lambda kv: -kv[1])
        add("warn", "length", f"Odd body proportions: {nlen:,} stretches where two connected points are too far apart",
            "Most: " + _names([f"{k} ({v:,} frames)" for k, v in top]) + ".",
            "Usually one of the two points sits on the wrong body part (e.g. left and right swapped). The skeleton "
            "check removes the point that does not fit.",
            {"label": "Add: skeleton check", "steps": [{"type": "skeleton", "params": {"k": 6.0, "min_tol": 10.0}}]},
            first_event("length"))
    elif not edges:
        add("info", "noskel", "No skeleton set",
            "Without lines between body parts TrackKit can't check body proportions.",
            "Set it in Display → Skeleton (or use the file's / DeepLabCut config's skeleton).")

    # 7) outside the video frame
    if size:
        W, H = size
        with np.errstate(invalid="ignore"):
            out = (X < -2) | (Y < -2) | (X > W + 2) | (Y > H + 2)
        nout = int(out.sum())
        if nout:
            f0 = int(np.flatnonzero(out.any(axis=1))[0])
            add("warn", "bounds", f"Outside the picture: {nout:,} positions are outside the video frame",
                "Points can't really be outside the camera picture.",
                "These are tracking errors; they distort positions and distances.",
                {"label": "Add: remove points outside the frame", "steps": [{"type": "bounds", "params": {"use_video": True}}]},
                f0)

    # 8) identity swaps between animals
    sw = find_swaps(X, Y, individuals, bodyparts)
    if sw:
        e = sw[0]
        nxt = next((x["frame"] for x in sw[1:] if {x["a"], x["b"]} == {e["a"], e["b"]}), n)
        add("bad", "swap", f"Identity swaps: animals seem to swap names {len(sw)} time{'s' if len(sw) > 1 else ''}",
            "First at frame " + str(e["frame"]) + f": {e['a']} and {e['b']}. Others: " + (", ".join(str(x["frame"]) for x in sw[1:8]) or "none") + ".",
            "After a swap every measure of one animal belongs to the other. Look at the frame: if they really swap, "
            "add a swap step from there to where they swap back.",
            {"label": f"Add: swap {e['a']} ⇄ {e['b']} from frame {e['frame']}",
             "steps": [{"type": "swap", "params": {"a": e["a"], "b": e["b"], "start": e["frame"], "end": max(e["frame"], nxt - 1)}}]},
            e["frame"])

    # 9) other things that help
    if not fps:
        add("info", "fps", "Frame rate unknown", "Times are shown in frames and speeds per frame.",
            "Set it in ③ Variables → Units (or open the video).")

    order = {"bad": 0, "warn": 1, "info": 2}
    F.sort(key=lambda f: (order[f["level"]], f["done"]))
    nbad = sum(f["level"] == "bad" for f in F)
    nwarn = sum(f["level"] == "warn" for f in F)
    if nbad:
        verdict = ("bad", "The tracking has serious problems – clean it before using the results, and look at the frames shown.")
    elif nwarn:
        verdict = ("warn", "Usable tracking, but it needs cleaning – the steps suggested below fix most of it.")
    else:
        verdict = ("ok", "Good tracking: nothing serious found.")
    return {"findings": F, "verdict": verdict[1], "level": verdict[0], "swaps": sw}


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


def compute_variables(defs: list, X, Y, tracks, fps=None, scale=None, unit="px", smooth_speed=0, Z=None):
    """defs in order; each may use earlier ones. Returns (values {id: array}, points {name: (x, y, z)}, info list).
    scale = pixels per unit (e.g. px per cm); fps converts per-frame to per-second. Z: 3D data (z or None).
    With 3D data speeds, distances and joint angles are 3D; directions (angle) are in the x–y plane."""
    n = X.shape[0]
    zc = (lambda i: Z[:, i]) if Z is not None else (lambda i: None)
    pts = {tr: (X[:, i], Y[:, i], zc(i)) for i, tr in enumerate(tracks)}
    for i, tr in enumerate(tracks):            # "nose" also works for "mouse1/nose" when there is one animal
        pts.setdefault(tr.split("/")[-1], (X[:, i], Y[:, i], zc(i)))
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
                x, y, z = P(prm["a"])
                w = int(prm.get("smooth", smooth_speed) or 0)
                if w > 1:
                    x = _nan_smooth(x, w); y = _nan_smooth(y, w)
                    z = _nan_smooth(z, w) if z is not None else None
                st = step_lengths(x[:, None], y[:, None], z[:, None] if z is not None else None)[:, 0] * k
                if typ == "travelled":
                    out = np.nancumsum(np.nan_to_num(st)); units = du
                else:
                    sp = st * per_s
                    if typ == "speed":
                        out, units = sp, f"{du}/{tu}"
                    else:
                        out = np.concatenate([[np.nan], np.diff(sp)]) * per_s; units = f"{du}/{tu}²"
            elif typ == "distance":
                (xa, ya, za), (xb, yb, zb) = P(prm["a"]), P(prm["b"])
                out, units = _dist(xa - xb, ya - yb, za - zb if za is not None and zb is not None else None) * k, du
            elif typ == "distance_fixed":
                xa, ya, _ = P(prm["a"])
                out, units = np.hypot(xa - float(prm.get("x", 0)), ya - float(prm.get("y", 0))) * k, du
            elif typ in ("angle", "angvel"):
                (xa, ya, _), (xb, yb, _) = P(prm["a"]), P(prm["b"])
                ang = np.degrees(np.arctan2(-(yb - ya), xb - xa))       # image y points down: flip so up = +90°
                if typ == "angle":
                    out, units = ang, "°"
                else:
                    ok = np.isfinite(ang)
                    un = ang.copy()
                    un[ok] = np.degrees(np.unwrap(np.radians(ang[ok])))
                    out = np.concatenate([[np.nan], np.diff(un)]) * per_s; units = f"°/{tu}"
            elif typ == "joint":
                (xa, ya, za), (xb, yb, zb), (xc, yc, zc_) = P(prm["a"]), P(prm["b"]), P(prm["c"])
                if za is not None and zb is not None and zc_ is not None:
                    v1 = np.stack([xa - xb, ya - yb, za - zb]); v2 = np.stack([xc - xb, yc - yb, zc_ - zb])
                else:
                    v1 = np.stack([xa - xb, ya - yb]); v2 = np.stack([xc - xb, yc - yb])
                with np.errstate(all="ignore"):
                    cos = (v1 * v2).sum(0) / (np.sqrt((v1 * v1).sum(0)) * np.sqrt((v2 * v2).sum(0)))
                out, units = np.degrees(np.arccos(np.clip(cos, -1, 1))), "°"
            elif typ == "centroid":
                names = prm.get("points") or []
                xs = np.stack([P(nm)[0] for nm in names]); ys = np.stack([P(nm)[1] for nm in names])
                zs = np.stack([P(nm)[2] for nm in names]) if all(P(nm)[2] is not None for nm in names) else None
                with np.errstate(all="ignore"):
                    import warnings
                    with warnings.catch_warnings():
                        warnings.simplefilter("ignore", RuntimeWarning)
                        avg = (lambda a: a.mean(0)) if prm.get("need_all") else (lambda a: np.nanmean(a, 0))
                        cx, cy = avg(xs), avg(ys)
                        cz = avg(zs) if zs is not None else None
                newpts[d["name"]] = (cx, cy, cz)
                out, units = None, "point"
            elif typ == "zone":
                x, y, _ = P(prm["a"])
                if prm.get("shape") == "circle":
                    inside = np.hypot(x - float(prm["cx"]), y - float(prm["cy"])) <= float(prm["r"])
                else:
                    inside = (x >= float(prm["x0"])) & (x <= float(prm["x1"])) & (y >= float(prm["y0"])) & (y <= float(prm["y1"]))
                out = np.where(np.isfinite(x), inside.astype(float), np.nan); units = "in zone"
            elif typ == "formula":
                names = {}
                for nm, (px, py, pz) in list(pts.items()) + list(newpts.items()):
                    names[ident(nm) + "_x"] = px; names[ident(nm) + "_y"] = py
                    if pz is not None:
                        names[ident(nm) + "_z"] = pz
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


# ============================================================================ zones (time, entries, latency) and heatmap
def zone_stats(inside: np.ndarray, fps=None, min_frames: int = 1) -> dict:
    """inside: 1 / 0 / NaN per frame. An entry is a stay of at least min_frames frames (shorter visits and
    shorter absences are ignored, so a point flickering on the border is not counted many times)."""
    v = np.asarray(inside, float)
    n = len(v)
    valid = np.isfinite(v)
    inn = (v > 0.5) & valid
    m = max(1, int(min_frames))
    if m > 1:
        # fill short absences, then drop short stays
        s0, s1 = runs(~inn & valid)
        for a, b in zip(s0, s1):
            if b - a < m and a > 0 and b < n and inn[a - 1] and inn[b]:
                inn[a:b] = True
        s0, s1 = runs(inn)
        for a, b in zip(s0, s1):
            if b - a < m:
                inn[a:b] = False
    s0, s1 = runs(inn)
    starts_inside = bool(len(s0) and s0[0] == 0)
    entries = len(s0) - (1 if starts_inside else 0)
    dur = (s1 - s0)
    per = (1.0 / fps) if fps else 1.0
    first = int(s0[0]) if len(s0) else None
    first_entry = int(s0[1] if starts_inside and len(s0) > 1 else (s0[0] if len(s0) and not starts_inside else -1))
    out = {
        "frames_inside": int(inn.sum()), "valid_frames": int(valid.sum()),
        "fraction": float(inn.sum() / valid.sum()) if valid.any() else None,
        "time_inside": float(inn.sum() * per),
        "entries": int(entries), "visits": int(len(s0)), "starts_inside": starts_inside,
        "latency": None if first is None else float(first * per),
        "latency_entry": None if first_entry < 0 else float(first_entry * per),
        "mean_visit": float(dur.mean() * per) if len(dur) else None,
        "longest_visit": float(dur.max() * per) if len(dur) else None,
        "unit": "s" if fps else "frames",
    }
    return out


def heatmap(x, y, size, bins=64, sigma=1.5):
    """Occupancy: fraction of frames per bin over the box size=(w, h). Returns (H, edges) with H rows = y."""
    w, h = size
    ok = np.isfinite(x) & np.isfinite(y)
    by = max(2, int(round(bins * h / max(w, 1))))
    H, _, _ = np.histogram2d(y[ok], x[ok], bins=[by, bins], range=[[0, h], [0, w]])
    if sigma > 0:
        H = ndimage.gaussian_filter(H, sigma)
    tot = H.sum()
    return (H / tot if tot else H), ok.sum()


# ============================================================================ egocentric coordinates
def egocentric(points: dict, origin: str, heading: str):
    """Coordinates in the animal's own frame: origin at `origin`, x axis pointing to `heading` (forward), y axis to
    the animal's left. points: {name: (x, y, …)} in image coordinates (y down). Returns ({name: (fx, ly)}, angle°)."""
    ox, oy = points[origin][0], points[origin][1]
    hx, hy = points[heading][0], points[heading][1]
    ang = np.arctan2(-(hy - oy), hx - ox)                     # direction of the body, image y flipped (up = +)
    c, s_ = np.cos(ang), np.sin(ang)
    out = {}
    for name, pt in points.items():
        dx, dy = pt[0] - ox, -(pt[1] - oy)                    # y up
        out[name] = (dx * c + dy * s_, -dx * s_ + dy * c)
    return out, np.degrees(ang)


# ============================================================================ frames worth labelling again
def worst_frames(X, Y, P, thr=0.6, n=20, min_gap=30, perframe=None, rows=None):
    """Frames where the tracker did worst: many unsure / missing points and problems from the check.
    Spread over the recording: two chosen frames are at least min_gap frames apart. Returns [(row, score)]."""
    N, T = X.shape
    with np.errstate(invalid="ignore"):
        miss = ~np.isfinite(X)
        low = np.isfinite(P) & (P < thr)
        mp = np.where(np.isfinite(P), P, np.nan)
    score = (miss | low).sum(1).astype(float)
    if perframe is not None and len(perframe) == N:
        score += 0.5 * np.asarray(perframe, float)
    if np.isfinite(mp).any():
        with np.errstate(invalid="ignore"), __import__("warnings").catch_warnings():
            __import__("warnings").simplefilter("ignore", RuntimeWarning)
            score += 1 - np.nan_to_num(np.nanmean(mp, 1), nan=0.0)          # tie-break: lower mean likelihood
    if miss.all(1).any():
        score[miss.all(1)] = -1                                  # nothing tracked at all: probably no animal
    cand = rows if rows is not None else np.arange(N)
    order = cand[np.argsort(-score[cand], kind="stable")]
    chosen = []
    taken = np.zeros(N, bool)
    for r in order:
        if score[r] <= 0 or len(chosen) >= n:
            break
        if taken[max(0, r - min_gap + 1):r + min_gap].any():
            continue
        chosen.append((int(r), float(score[r])))
        taken[r] = True
    return sorted(chosen)
