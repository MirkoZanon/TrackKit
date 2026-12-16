"""Things TrackKit makes from a dataset besides tables: a video with the points drawn on it, a heatmap picture,
and the frames where the tracker did worst, ready to be labelled again in DeepLabCut.

Everything is written to the dataset's trackkit/ folder; the raw video and the tracking files are only read.
"""
from __future__ import annotations

import csv
import os
import re
from pathlib import Path

import cv2
import numpy as np

import processing as pr

INTERP, MANUAL = pr.INTERP, pr.MANUAL


def _bgr(hex_color: str):
    h = hex_color.lstrip("#")
    if len(h) != 6:
        return (255, 255, 255)
    r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    return (b, g, r)


# ============================================================================ video with the points drawn on it
def render_video(out: Path, video_path: str, rows: np.ndarray, frames: np.ndarray, X, Y, S, colors, opts: dict,
                 edges=None, names=None, extra=None, zones=None, progress=None, cancelled=None) -> dict:
    """rows: the data rows to draw (in order); frames[row] = frame number in the video. X, Y: (rows, tracks) in
    video pixels. colors: one '#rrggbb' per track. opts: size, trail, names, skeleton, scale (0.25–1), marks
    (interpolated / corrected points marked), fps. extra: {name: (x, y)} new points (diamonds).
    zones: [(name, params)]. progress(k, total) is called now and then; cancelled() -> True stops."""
    cap = cv2.VideoCapture(str(video_path))
    if not cap.isOpened():
        raise OSError(f"The video {Path(video_path).name} can't be opened.")
    W = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)); H = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    vfps = float(cap.get(cv2.CAP_PROP_FPS) or 0) or 30.0
    sc = float(opts.get("scale") or 1.0)
    sc = min(1.0, max(0.1, sc))
    ow, oh = max(2, int(round(W * sc)) // 2 * 2), max(2, int(round(H * sc)) // 2 * 2)
    fps_out = float(opts.get("fps") or vfps) * float(opts.get("speed") or 1.0)
    tmp = out.with_name(out.stem + ".partial" + out.suffix)
    wr = cv2.VideoWriter(str(tmp), cv2.VideoWriter_fourcc(*"mp4v"), fps_out, (ow, oh))
    if not wr.isOpened():
        cap.release()
        raise OSError("Could not write the video (no mp4 encoder available).")
    size = float(opts.get("size") or 5) * sc * max(1.0, W / 1280) ** 0.5
    r_pt = max(1, int(round(size)))
    lw = max(1, int(round(size * 0.4)))
    trail = int(opts.get("trail") or 0)
    show_names = bool(opts.get("names"))
    marks = opts.get("marks", True)
    cols = [_bgr(c) for c in colors]
    T = X.shape[1]
    shift = 4                                       # sub-pixel drawing (cv2 fixed point)
    F = float(1 << shift)

    def P(x, y):
        return (int(round(x * sc * F)), int(round(y * sc * F)))
    pos = -1
    total = len(rows)
    try:
        for k, r in enumerate(rows):
            if cancelled and cancelled():
                raise InterruptedError
            fr = int(frames[r])
            if fr != pos:
                if not (0 < fr - pos <= 30):
                    cap.set(cv2.CAP_PROP_POS_FRAMES, fr)
                else:
                    for _ in range(fr - pos - 1):
                        cap.grab()
            ok, img = cap.read()
            pos = fr
            if not ok:
                img = np.zeros((H, W, 3), np.uint8)
            if sc != 1.0:
                img = cv2.resize(img, (ow, oh), interpolation=cv2.INTER_AREA)
            if opts.get("dim"):
                img = cv2.convertScaleAbs(img, alpha=1 - float(opts["dim"]), beta=0)
            for name, p in (zones or []):
                c = (255, 255, 255)
                if p.get("shape") == "circle":
                    cv2.circle(img, P(float(p["cx"]), float(p["cy"])), int(float(p["r"]) * sc * F), c, 1, cv2.LINE_AA, shift)
                    tl = (float(p["cx"]) - float(p["r"]), float(p["cy"]) - float(p["r"]))
                else:
                    cv2.rectangle(img, P(float(p["x0"]), float(p["y0"])), P(float(p["x1"]), float(p["y1"])), c, 1, cv2.LINE_AA, shift)
                    tl = (float(p["x0"]), float(p["y0"]))
                cv2.putText(img, name, (int(tl[0] * sc) + 4, int(tl[1] * sc) + 14), cv2.FONT_HERSHEY_SIMPLEX, 0.4, c, 1, cv2.LINE_AA)
            if trail > 0:
                a0 = max(0, k - trail)
                seg = rows[a0:k + 1]
                for t in range(T):
                    xs, ys = X[seg, t], Y[seg, t]
                    for j in range(1, len(seg)):
                        if np.isfinite(xs[j]) and np.isfinite(xs[j - 1]):
                            cv2.line(img, P(xs[j - 1], ys[j - 1]), P(xs[j], ys[j]), cols[t], max(1, lw // 2 + 1), cv2.LINE_AA, shift)
            if edges:
                for a, b in edges:
                    if np.isfinite(X[r, a]) and np.isfinite(X[r, b]):
                        cv2.line(img, P(X[r, a], Y[r, a]), P(X[r, b], Y[r, b]), (230, 230, 230), lw, cv2.LINE_AA, shift)
            for t in range(T):
                x, y = X[r, t], Y[r, t]
                if not np.isfinite(x):
                    continue
                c = P(x, y)
                cv2.circle(img, c, int(r_pt * F), cols[t], -1, cv2.LINE_AA, shift)
                cv2.circle(img, c, int(r_pt * F), (30, 30, 30), 1, cv2.LINE_AA, shift)
                if marks and S is not None and S[r, t] & (INTERP | MANUAL):
                    cv2.circle(img, c, int((r_pt + 3) * F), (77, 169, 255) if S[r, t] & INTERP else (253, 181, 196),
                               1, cv2.LINE_AA, shift)
                if show_names and names:
                    cv2.putText(img, names[t], (int(x * sc) + r_pt + 3, int(y * sc) - r_pt), cv2.FONT_HERSHEY_SIMPLEX,
                                0.4, (255, 255, 255), 1, cv2.LINE_AA)
            for name, (ex, ey) in (extra or {}).items():
                if np.isfinite(ex[r]):
                    cx, cy = int(round(ex[r] * sc)), int(round(ey[r] * sc))
                    d = r_pt + 2
                    pts = np.array([[cx, cy - d], [cx + d, cy], [cx, cy + d], [cx - d, cy]], np.int32)
                    cv2.fillPoly(img, [pts], (255, 255, 255), cv2.LINE_AA)
                    cv2.polylines(img, [pts], True, (20, 20, 20), 1, cv2.LINE_AA)
            if opts.get("stamp", True):
                cv2.putText(img, f"{fr}", (8, oh - 10), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (255, 255, 255), 1, cv2.LINE_AA)
            wr.write(img)
            if progress and (k % 25 == 0 or k == total - 1):
                progress(k + 1, total)
    except InterruptedError:
        wr.release(); cap.release()
        try:
            tmp.unlink()
        except OSError:
            pass
        raise
    wr.release(); cap.release()
    os.replace(tmp, out)
    return {"path": str(out), "frames": total, "size": [ow, oh], "fps": fps_out}


# ============================================================================ heatmap picture
def heatmap_png(x, y, size, background_jpg: bytes | None = None, bins=64, sigma=1.5, zones=None, max_w=1280) -> bytes:
    """The occupancy of one point as a colour picture over the (median) background of the video."""
    w, h = size
    H, n = pr.heatmap(x, y, (w, h), bins=bins, sigma=sigma)
    ow = int(min(max_w, max(64, w)))
    oh = max(2, int(round(h * ow / max(w, 1))))
    if background_jpg:
        bg = cv2.imdecode(np.frombuffer(background_jpg, np.uint8), cv2.IMREAD_COLOR)
        bg = cv2.resize(bg, (ow, oh), interpolation=cv2.INTER_AREA)
        bg = cv2.cvtColor(cv2.cvtColor(bg, cv2.COLOR_BGR2GRAY), cv2.COLOR_GRAY2BGR)
    else:
        bg = np.full((oh, ow, 3), 38, np.uint8)
    if H.max() > 0:
        v = H / np.percentile(H[H > 0], 99) if (H > 0).any() else H
        v = np.clip(v, 0, 1)
        up = cv2.resize(v.astype(np.float32), (ow, oh), interpolation=cv2.INTER_CUBIC)
        up = np.clip(up, 0, 1)
        col = cv2.applyColorMap((up * 255).astype(np.uint8), cv2.COLORMAP_INFERNO)
        a = (np.clip(up * 1.6, 0, 0.85))[:, :, None]
        img = (bg * (1 - a) + col * a).astype(np.uint8)
    else:
        img = bg
    s = ow / max(w, 1)
    for name, p in (zones or []):
        if p.get("shape") == "circle":
            cv2.circle(img, (int(float(p["cx"]) * s), int(float(p["cy"]) * s)), int(float(p["r"]) * s), (255, 255, 255), 1, cv2.LINE_AA)
            tl = (float(p["cx"]) - float(p["r"]), float(p["cy"]) - float(p["r"]))
        else:
            cv2.rectangle(img, (int(float(p["x0"]) * s), int(float(p["y0"]) * s)), (int(float(p["x1"]) * s), int(float(p["y1"]) * s)),
                          (255, 255, 255), 1, cv2.LINE_AA)
            tl = (float(p["x0"]), float(p["y0"]))
        cv2.putText(img, name, (int(tl[0] * s) + 4, int(tl[1] * s) + 14), cv2.FONT_HERSHEY_SIMPLEX, 0.45, (255, 255, 255), 1, cv2.LINE_AA)
    ok, buf = cv2.imencode(".png", img)
    return buf.tobytes()


# ============================================================================ frames to label again in DeepLabCut
def find_dlc_config(path: Path):
    d = Path(path).parent
    for _ in range(5):
        if (d / "config.yaml").exists():
            return d / "config.yaml"
        if d.parent == d:
            break
        d = d.parent
    return None


def _yaml_value(text: str, key: str):
    m = re.search(rf"(?m)^{re.escape(key)}:\s*(.+?)\s*$", text)
    return m.group(1).strip("'\"") if m else None


def export_dlc_frames(out_root: Path, video_path: str, rows, frames, X, Y, ds, scorer=None, multi=None,
                      progress=None) -> dict:
    """PNG images of the chosen frames and a CollectedData_<scorer>.csv with the current points filled in,
    in DeepLabCut's labeled-data layout: <out_root>/labeled-data/<video name>/img00123.png."""
    vstem = Path(video_path).stem
    folder = out_root / "labeled-data" / vstem
    folder.mkdir(parents=True, exist_ok=True)
    cfg = find_dlc_config(ds.path)
    if scorer is None:
        scorer = (_yaml_value(cfg.read_text(errors="replace"), "scorer") if cfg else None) or "TrackKit"
    if multi is None:
        multi = len(ds.individuals) > 1
    cap = cv2.VideoCapture(str(video_path))
    if not cap.isOpened():
        raise OSError(f"The video {Path(video_path).name} can't be opened.")
    nv = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    width = len(str(max(nv, int(max(frames[r] for r in rows)) + 1)))
    names = []
    for k, r in enumerate(rows):
        fr = int(frames[r])
        cap.set(cv2.CAP_PROP_POS_FRAMES, fr)
        ok, img = cap.read()
        if not ok:
            continue
        name = f"img{fr:0{width}d}.png"
        cv2.imwrite(str(folder / name), img)
        names.append((r, name))
        if progress:
            progress(k + 1, len(rows))
    cap.release()
    nb = len(ds.bodyparts)
    hdr_i, hdr_b, hdr_c, cols = [], [], [], []
    for t in range(X.shape[1]):
        ind, bp = ds.track_parts(t)
        for co, arr in (("x", X[:, t]), ("y", Y[:, t])):
            hdr_i.append(ind or "individual1"); hdr_b.append(bp); hdr_c.append(co); cols.append(arr)
    fn = folder / f"CollectedData_{scorer}.csv"
    with open(fn, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        lead = ["scorer", "", ""]
        w.writerow(lead + [scorer] * len(cols))
        if multi:
            w.writerow(["individuals", "", ""] + hdr_i)
        w.writerow(["bodyparts", "", ""] + hdr_b)
        w.writerow(["coords", "", ""] + hdr_c)
        for r, name in names:
            w.writerow(["labeled-data", vstem, name] + [("" if not np.isfinite(c[r]) else f"{c[r]:.2f}") for c in cols])
    readme = out_root / "README_DeepLabCut.txt"
    readme.write_text(
        "Frames chosen by TrackKit where the tracking was worst, to label them again and improve the network.\n\n"
        f"Folder: labeled-data/{vstem}/  ({len(names)} images + CollectedData_{scorer}.csv)\n"
        "The csv already contains TrackKit's points (cleaned data) as a starting point: CHECK AND CORRECT EVERY FRAME.\n"
        "Delete the points that are not visible.\n\n"
        "How to use it:\n"
        f"1. Copy the folder labeled-data/{vstem} into the labeled-data folder of your DeepLabCut project\n"
        + (f"   (found: {cfg.parent}).\n" if cfg else "   (the folder that contains config.yaml).\n") +
        "   If a folder with that name exists already, copy only the images and merge the csv rows by hand,\n"
        "   or rename the folder.\n"
        f"2. The scorer in config.yaml must be '{scorer}' (it is the name in the csv file name).\n"
        "3. In Python:  import deeplabcut; deeplabcut.convertcsv2h5('path/to/config.yaml', userfeedback=False)\n"
        "4. Correct the labels: deeplabcut.label_frames('path/to/config.yaml') and open this folder.\n"
        "5. deeplabcut.merge_datasets(...) / create_training_dataset(...) and train again, as usual.\n",
        encoding="utf-8")
    _ = nb
    return {"folder": str(folder), "csv": str(fn), "images": len(names), "scorer": scorer,
            "config": str(cfg) if cfg else None, "readme": str(readme)}
