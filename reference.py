"""Compare the original tracking with a file of your own (e.g. coordinates you cleaned or smoothed in another program):
which points and frames match, whether units and position agree, and the two data sets aligned frame by frame."""
from __future__ import annotations

import re

import numpy as np

import processing as pr


def _norm(s: str) -> str:
    return re.sub(r"[^0-9a-z]", "", str(s).lower())


def match_tracks(orig_tracks, orig_bps, n_ind, ref_tracks, ref_bps, ref_n_ind) -> tuple[dict, str]:
    """{original track index: reference track index} and how they were matched."""
    exact = {t: ref_tracks.index(name) for t, name in enumerate(orig_tracks) if name in ref_tracks}
    if len(exact) == len(orig_tracks):
        return exact, "by name"
    rn = {_norm(n): k for k, n in enumerate(ref_tracks)}
    loose = {t: rn[_norm(name)] for t, name in enumerate(orig_tracks) if _norm(name) in rn}
    if len(loose) > len(exact):
        exact, how = loose, "by name (ignoring case, spaces and _ / -)"
    else:
        how = "by name"
    # several animals in the original, one in your file with the same body parts: not the same thing – say so
    if not exact and n_ind == 1 and ref_n_ind == 1 and len(orig_bps) == len(ref_bps):
        return {t: t for t in range(len(orig_tracks))}, "by position (the point names differ – check that the order is the same)"
    return exact, how


def align_frames(orig_frames, ref_frames, n_ref_rows):
    """Row of the reference file for each original row (-1 = none) and how they were aligned."""
    of = np.asarray(orig_frames)
    rf = np.asarray(ref_frames)
    explicit = not np.array_equal(rf, np.arange(len(rf)))
    if explicit or not np.array_equal(of, np.arange(len(of))):
        pos = {int(f): k for k, f in enumerate(rf)}
        rows = np.array([pos.get(int(f), -1) for f in of])
        if (rows >= 0).sum() >= 0.5 * min(len(of), len(rf)):
            return rows, "by frame number"
    rows = np.arange(len(of))
    rows[rows >= n_ref_rows] = -1
    return rows, "row by row (your file has no frame column)"


def compare(ds, ref, proj=None) -> dict:
    """Align the reference data set `ref` with the original `ds`. Returns aligned arrays (frames × tracks, NaN where
    your file has nothing) and a report: findings in plain words (level ok / warn / bad) and numbers."""
    tracks = ds.tracks
    n, T = ds.x.shape
    tmap, how_t = match_tracks(tracks, ds.bodyparts, len(ds.individuals), ref.tracks, ref.bodyparts, len(ref.individuals))
    rows, how_f = align_frames(ds.frames, ref.frames, ref.n)
    X = np.full((n, T), np.nan)
    Y = np.full((n, T), np.nan)
    Z = np.full((n, T), np.nan) if ds.z is not None else None
    ok_rows = rows >= 0
    for t, k in tmap.items():
        X[ok_rows, t] = ref.x[rows[ok_rows], k]
        Y[ok_rows, t] = ref.y[rows[ok_rows], k]
        if Z is not None and ref.z is not None:
            Z[ok_rows, t] = ref.z[rows[ok_rows], k]
    F = []

    def add(level, text):
        F.append({"level": level, "text": text})

    # points
    missing_in_ref = [tracks[t] for t in range(T) if t not in tmap]
    extra_in_ref = [ref.tracks[k] for k in range(len(ref.tracks)) if k not in set(tmap.values())]
    if not tmap:
        add("bad", f"No point of your file matches the original. Original: {pr._names(tracks, 6)}. "
                   f"Your file: {pr._names(ref.tracks, 6)}. Name the columns like the original (e.g. nose_x, nose_y).")
    else:
        add("ok" if not missing_in_ref else "warn",
            f"{len(tmap)} of {T} points matched {how_t}." + (f" Not in your file: {pr._names(missing_in_ref)}." if missing_in_ref else ""))
        if "position" in how_t:
            F[-1]["level"] = "warn"
    if extra_in_ref:
        add("info", f"In your file but not in the original (ignored): {pr._names(extra_in_ref)}.")
    # frames
    nmatch = int(ok_rows.sum())
    if ref.n == n and "row by row" in how_f:
        add("ok", f"Same number of frames ({n:,}), matched row by row.")
    elif nmatch == n and ref.n == n:
        add("ok", f"All {n:,} frames matched {how_f}.")
    else:
        lvl = "warn" if nmatch >= 0.5 * n else "bad"
        add(lvl, f"Frames: the original has {n:,}, your file {ref.n:,}; {nmatch:,} matched {how_f}."
                 + (" The other frames show only the original." if nmatch < n else ""))
    if ds.z is not None and ref.z is None:
        add("warn", "The original is 3D, your file has only x and y: z is not compared.")
    # units and position (does your file use the same coordinates?)
    if tmap and nmatch:
        cols = list(tmap)
        ox, oy, rx, ry = ds.x[:, cols], ds.y[:, cols], X[:, cols], Y[:, cols]
        both = np.isfinite(ox) & np.isfinite(rx)
        if both.sum() > 10:
            with np.errstate(all="ignore"):
                so = np.nanstd(np.where(both, ox, np.nan)) + np.nanstd(np.where(both, oy, np.nan))
                sr = np.nanstd(np.where(both, rx, np.nan)) + np.nanstd(np.where(both, ry, np.nan))
                ratio = sr / so if so > 0 else np.nan
                d = np.hypot(rx - ox, ry - oy)[both]
                med = float(np.median(d))
                spread = float(np.nanstd(ox[both]) + np.nanstd(oy[both])) / 2
            if np.isfinite(ratio) and not 0.8 < ratio < 1.25:
                add("bad", f"Your coordinates spread {ratio:.3g} × as much as the original: they seem to be in other units "
                           f"(e.g. cm or mm instead of pixels) or scaled. Convert them to the original's units first.")
            elif spread > 0 and med > 0.25 * spread:
                add("bad", f"Your points are on average {med:.1f} px away from the original – more than a cleaning moves "
                           "them. Are the frames shifted, or the coordinates moved (another origin, flipped y)?")
            else:
                add("ok", f"Same coordinates: your points are on average {med:.2f} px from the original (at most {float(d.max()):.1f}).")
    # what is different
    with np.errstate(invalid="ignore"):
        o_has = np.isfinite(ds.x) & np.isfinite(ds.y)
        r_has = np.isfinite(X) & np.isfinite(Y)
        dist = pr._dist(X - ds.x, Y - ds.y, None if Z is None or ref.z is None else Z - ds.z)
    matched_cols = np.zeros(T, bool)
    matched_cols[list(tmap)] = True
    region = ok_rows[:, None] & matched_cols[None, :]
    removed = region & o_has & ~r_has
    filled = region & ~o_has & r_has
    moved = region & o_has & r_has & (dist > 1e-3)
    st = np.zeros((n, T), np.uint8)
    st[removed] |= pr.REMOVED
    st[filled] |= pr.INTERP
    st[moved] |= pr.SMOOTHED
    st[~r_has] |= pr.MISSING
    info = {"moved": int(moved.sum()), "removed": int(removed.sum()), "filled": int(filled.sum())}
    if info["moved"]:
        dm = np.where(moved, dist, 0.0)
        k = int(np.argmax(dm))
        info.update(mean_move=float(dist[moved].mean()), max_move=float(dm.flat[k]), max_frame=int(k // T), max_track=int(k % T))
    else:
        info.update(mean_move=0.0, max_move=0.0)
    level = "bad" if any(f["level"] == "bad" for f in F) else "warn" if any(f["level"] == "warn" for f in F) else "ok"
    return {"x": X, "y": Y, "z": Z if (Z is not None and ref.z is not None) else None, "st": st, "info": info,
            "findings": F, "level": level, "matched": len(tmap), "frames_matched": nmatch}
