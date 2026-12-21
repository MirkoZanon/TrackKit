"""Reading and writing pose-tracking files, and finding them (with their videos) in a folder.

Every format is turned into the same thing, a ``Dataset``:
    x, y, p   arrays of shape (frames, tracks)   – p (likelihood / score) is NaN when the format has none
    tracks    one per (individual, bodypart); named "bodypart" or "individual/bodypart"

Supported:
  * DeepLabCut  .csv / .h5 (single- and multi-animal, also *_filtered files) – Lightning Pose and
    other tools that write the DLC format (scorer / bodyparts / coords header) are read the same way
  * SLEAP       analysis .h5 (File → Export Analysis HDF5) and the SLEAP .csv export
  * YOLO pose   (Ultralytics) label folders: one .txt per frame (save_txt=True)
  * generic     .csv with columns such as  nose_x, nose_y, nose_likelihood  (or .score / _p / _conf)
"""
from __future__ import annotations

import csv
import io
import json
import os
import pickle
import re
import shutil
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

VIDEO_EXTS = {".mp4", ".avi", ".mov", ".mkv", ".m4v", ".mpg", ".mpeg", ".wmv", ".webm", ".mj2"}
OUT_DIR_NAME = "trackkit"          # results and saved work go to <data folder>/trackkit
SKIP_DIRS = {OUT_DIR_NAME, ".git", "__pycache__", ".venv", "venv", "node_modules", ".ipynb_checkpoints"}
MAX_DEPTH = 5

COCO17 = ["nose", "left_eye", "right_eye", "left_ear", "right_ear", "left_shoulder", "right_shoulder",
          "left_elbow", "right_elbow", "left_wrist", "right_wrist", "left_hip", "right_hip",
          "left_knee", "right_knee", "left_ankle", "right_ankle"]

COCO17_SKELETON = [["left_ear", "left_eye"], ["right_ear", "right_eye"], ["left_eye", "nose"], ["right_eye", "nose"],
                   ["left_shoulder", "right_shoulder"], ["left_shoulder", "left_elbow"], ["left_elbow", "left_wrist"],
                   ["right_shoulder", "right_elbow"], ["right_elbow", "right_wrist"], ["left_shoulder", "left_hip"],
                   ["right_shoulder", "right_hip"], ["left_hip", "right_hip"], ["left_hip", "left_knee"],
                   ["left_knee", "left_ankle"], ["right_hip", "right_knee"], ["right_knee", "right_ankle"]]

FORMAT_NAMES = {"dlc": "DeepLabCut", "dlc-ma": "DeepLabCut (multi-animal)", "sleap-h5": "SLEAP analysis .h5",
                "sleap-csv": "SLEAP .csv", "yolo": "YOLO pose labels", "generic": "Table (.csv)",
                "anipose": "Anipose 3D (.csv)", "dannce": "DANNCE 3D (.mat)", "facemap": "Facemap (.h5)",
                "mmpose": "MMPose (.json)", "idtracker": "idtracker.ai", "trex": "TRex", "nwb": "NWB (ndx-pose)"}


class ReadError(Exception):
    """Shown to the user as is."""


@dataclass
class Dataset:
    path: Path
    fmt: str
    individuals: list
    bodyparts: list
    x: np.ndarray
    y: np.ndarray
    p: np.ndarray
    frames: np.ndarray            # frame number of each row
    scorer: str = ""
    skeleton: list = field(default_factory=list)       # [[bodypart, bodypart], ...]
    meta: dict = field(default_factory=dict)
    notes: list = field(default_factory=list)          # remarks for the user
    z: np.ndarray | None = None                        # 3D data (Anipose, DANNCE, DeepLabCut 3D): z, else None

    @property
    def n(self) -> int:
        return self.x.shape[0]

    @property
    def tracks(self) -> list:
        if len(self.individuals) <= 1:
            return list(self.bodyparts)
        return [f"{i}/{b}" for i in self.individuals for b in self.bodyparts]

    def track_parts(self, t: int) -> tuple:
        nb = len(self.bodyparts)
        return self.individuals[t // nb], self.bodyparts[t % nb]

    @property
    def dims(self) -> int:
        return 3 if self.z is not None else 2

    @property
    def has_likelihood(self) -> bool:
        return bool(np.isfinite(self.p).any())


# ============================================================================ helpers
def _num_block(lines: list[str], usecols) -> np.ndarray:
    """Parse comma separated numbers fast; empty cells become NaN."""
    if not lines:
        return np.zeros((0, len(usecols)))
    text = "\n".join(lines)
    text = re.sub(r"(?<=,)(?=,|\n|$)", "nan", text)
    text = re.sub(r"(?m)^(?=,)", "nan", text)
    try:
        arr = np.loadtxt(io.StringIO(text), delimiter=",", usecols=usecols, ndmin=2, dtype=np.float64,
                         comments=None, quotechar='"')
    except ValueError as exc:
        raise ReadError(f"Some values in the table are not numbers ({str(exc)[:120]}).") from exc
    return arr


def _read_lines(path: Path) -> list[str]:
    with open(path, "r", encoding="utf-8-sig", errors="replace", newline="") as f:
        return [l.rstrip("\r\n") for l in f]


def _split(line: str) -> list[str]:
    return next(csv.reader([line]))


class _SafeUnpickler(pickle.Unpickler):
    """Column names in DLC .h5 files are stored as tiny pickles of lists/tuples of text.
    Only plain lists, tuples, numbers and text are allowed – never code."""
    def find_class(self, module, name):  # noqa: D401
        raise ReadError("Unexpected content in the .h5 file (not a plain DeepLabCut table).")


def _unpickle(b) -> object:
    if isinstance(b, np.ndarray):
        b = b.tobytes()
    if isinstance(b, np.bytes_):
        b = bytes(b)
    return _SafeUnpickler(io.BytesIO(b)).load()


def count_lines(path: Path) -> int:
    n = 0
    with open(path, "rb") as f:
        while chunk := f.read(1 << 20):
            n += chunk.count(b"\n")
    return n


# ============================================================================ DeepLabCut
def _dlc_from_columns(path, cols: list[tuple], values: np.ndarray, index, fmt_hint="dlc") -> Dataset:
    """cols: one tuple per column, (scorer, [individual,] bodypart, coord)."""
    if not cols:
        raise ReadError("No columns found.")
    multi = len(cols[0]) == 4
    scorer = str(cols[0][0])
    inds, bps = [], []
    where = {}
    for j, c in enumerate(cols):
        ind, bp, co = (str(c[1]), str(c[2]), str(c[3]).lower()) if multi else ("", str(c[1]), str(c[2]).lower())
        if ind not in inds:
            inds.append(ind)
        if bp not in bps:
            bps.append(bp)
        where[(ind, bp, co)] = j
    # multi-animal files have "single" bodyparts (individual "single") that the others don't have: keep one grid
    n = values.shape[0]
    ni, nb = len(inds), len(bps)
    x = np.full((n, ni * nb), np.nan)
    y = np.full_like(x, np.nan)
    p = np.full_like(x, np.nan)
    has_z = any(co == "z" for (_, _, co) in where)
    z = np.full_like(x, np.nan) if has_z else None
    present = np.zeros(ni * nb, bool)
    notes = []
    for a, ind in enumerate(inds):
        for b, bp in enumerate(bps):
            t = a * nb + b
            if (ind, bp, "x") in where:
                x[:, t] = values[:, where[(ind, bp, "x")]]
                y[:, t] = values[:, where[(ind, bp, "y")]]
                present[t] = True
                if z is not None and (ind, bp, "z") in where:
                    z[:, t] = values[:, where[(ind, bp, "z")]]
                if (ind, bp, "likelihood") in where:
                    p[:, t] = values[:, where[(ind, bp, "likelihood")]]
    frames = _frames_from_index(index, n)
    ds = Dataset(path=Path(path), fmt="dlc-ma" if multi and ni > 1 else "dlc", individuals=inds if multi else [""],
                 bodyparts=bps, x=x, y=y, p=p, frames=frames, scorer=scorer, notes=notes, z=z)
    ds.meta["multi"] = multi
    ds.meta["present"] = present.tolist()
    return ds


def _frames_from_index(index, n) -> np.ndarray:
    try:
        f = np.asarray(index, dtype=np.float64)
        if f.shape == (n,) and np.isfinite(f).all():
            return f.astype(np.int64)
    except (TypeError, ValueError):
        pass
    return np.arange(n, dtype=np.int64)       # labelled-data files have image paths as index


_COORDS = {"x", "y", "z", "likelihood"}


def _is_coords_row(r) -> bool:
    """The DLC header row with x / y / likelihood (labelled 'coords', or unlabelled when pandas wrote it without names)."""
    cells = [c.strip().lower() for c in r]
    if not cells:
        return False
    if "coords" in cells[:4]:
        return True
    rest = [c for c in cells if c]
    return len(rest) >= 2 and "x" in rest and "y" in rest and sum(c in _COORDS for c in rest) >= len(rest) - 1


def read_dlc_csv(path: Path) -> Dataset:
    lines = _read_lines(path)
    head = [_split(l) for l in lines[:6]]
    k = next((i for i, r in enumerate(head) if _is_coords_row(r)), None)
    if k is None:
        raise ReadError("This is not a DeepLabCut table (no 'coords' header row).")
    coords = head[k]
    first = next(i for i, c in enumerate(coords) if c.strip().lower() in ("x", "y", "z", "likelihood"))
    nidx = first
    rows = head[: k + 1]
    ncol = len(coords) - nidx
    cols = [tuple(r[nidx + j] if nidx + j < len(r) else "" for r in rows) for j in range(ncol)]
    body = [l for l in lines[k + 1:] if l.strip()]
    values = _num_block(body, usecols=range(nidx, nidx + ncol))
    index = [l.split(",", 1)[0] for l in body] if nidx == 1 else None
    ds = _dlc_from_columns(path, cols, values, index)
    ds.meta.update(index_cols=nidx, header_rows=k + 1, source="csv")
    return ds


def read_dlc_h5(path: Path) -> Dataset:
    import h5py
    with h5py.File(path, "r") as f:
        keys = list(f.keys())
        key = "df_with_missing" if "df_with_missing" in f else (keys[0] if keys else None)
        if key is None:
            raise ReadError("Empty .h5 file.")
        g = f[key]
        if "table" in g:                                   # pandas "table" format (what DeepLabCut writes)
            tab = g["table"]
            data = tab[:]
            blocks = sorted([n for n in data.dtype.names if n.startswith("values_block_")],
                            key=lambda s: int(s.rsplit("_", 1)[1]))
            cols, vals = [], []
            for bn in blocks:
                kind = _unpickle(tab.attrs[f"{bn}_kind"])
                v = np.asarray(data[bn], dtype=np.float64)
                if v.ndim == 1:
                    v = v[:, None]
                cols += [tuple(c) if isinstance(c, (tuple, list)) else (c,) for c in kind]
                vals.append(v)
            values = np.concatenate(vals, axis=1)
            index = data["index"] if "index" in data.dtype.names else None
        elif "block0_values" in g:                          # pandas "fixed" format
            nlev = int(g.attrs.get("axis0_nlevels", 1))
            levels = [[_txt(v) for v in g[f"axis0_level{i}"][:]] for i in range(nlev)]
            labels = [g[f"axis0_label{i}"][:] for i in range(nlev)]
            cols = [tuple(levels[i][labels[i][j]] for i in range(nlev)) for j in range(len(labels[0]))]
            values = np.asarray(g["block0_values"][:], dtype=np.float64)
            index = g["axis1"][:] if "axis1" in g else None
        else:
            raise ReadError("This .h5 file is not a DeepLabCut table.")
    if not cols or len(cols[0]) not in (3, 4):
        raise ReadError("This .h5 file is not a DeepLabCut table (unexpected columns).")
    ds = _dlc_from_columns(path, cols, values, index)
    ds.meta.update(index_cols=1, header_rows=len(cols[0]), source="h5")
    return ds


def _txt(v) -> str:
    return v.decode("utf-8", "replace") if isinstance(v, (bytes, np.bytes_)) else str(v)


# ============================================================================ SLEAP
def read_sleap_h5(path: Path) -> Dataset:
    import h5py
    with h5py.File(path, "r") as f:
        if "tracks" not in f or "node_names" not in f:
            raise ReadError("Not a SLEAP analysis file (no 'tracks' / 'node_names').")
        nodes = [_txt(v) for v in f["node_names"][:]]
        tr = f["tracks"][:]
        sc = f["point_scores"][:] if "point_scores" in f else None
        tnames = [_txt(v) for v in f["track_names"][:]] if "track_names" in f else []
        edges = []
        if "edge_names" in f:
            edges = [[_txt(a), _txt(b)] for a, b in f["edge_names"][:]]
        elif "edge_inds" in f:
            edges = [[nodes[int(a)], nodes[int(b)]] for a, b in f["edge_inds"][:]]
        vpath = _txt(f["video_path"][()]) if "video_path" in f else ""
    nn = len(nodes)
    # SLEAP stores (tracks, 2, nodes, frames); with transpose=False the order is (frames, nodes, 2, tracks)
    if tr.ndim != 4:
        raise ReadError("Unexpected shape of 'tracks' in the SLEAP file.")
    if tr.shape[1] == 2 and tr.shape[2] == nn:
        loc = np.transpose(tr, (3, 2, 1, 0))         # -> frames, nodes, 2, tracks
        scores = np.transpose(sc, (2, 1, 0)) if sc is not None and sc.ndim == 3 else None  # frames, nodes, tracks
    elif tr.shape[1] == nn and tr.shape[2] == 2:
        loc = tr
        scores = sc if sc is not None and sc.ndim == 3 else None
    else:
        raise ReadError(f"Unexpected shape of 'tracks' {tr.shape} in the SLEAP file.")
    nf, _, _, nt = loc.shape
    if not tnames or len(tnames) != nt:
        tnames = [f"track_{i}" for i in range(nt)] if nt > 1 else [""]
    tnames = [t or f"track_{i}" for i, t in enumerate(tnames)] if nt > 1 else [""]
    x = np.full((nf, nt * nn), np.nan)
    y = np.full_like(x, np.nan)
    p = np.full_like(x, np.nan)
    for a in range(nt):
        x[:, a * nn:(a + 1) * nn] = loc[:, :, 0, a]
        y[:, a * nn:(a + 1) * nn] = loc[:, :, 1, a]
        if scores is not None and scores.shape == (nf, nn, nt):
            p[:, a * nn:(a + 1) * nn] = scores[:, :, a]
    ds = Dataset(path=Path(path), fmt="sleap-h5", individuals=tnames, bodyparts=nodes, x=x, y=y, p=p,
                 frames=np.arange(nf, dtype=np.int64), scorer="SLEAP", skeleton=edges)
    ds.meta.update(video_path=vpath, layout="tracks_first" if tr.shape[1] == 2 else "frames_first")
    return ds


def read_sleap_csv(path: Path) -> Dataset:
    lines = _read_lines(path)
    hdr = _split(lines[0])
    low = [h.strip() for h in hdr]
    if "frame_idx" not in low:
        raise ReadError("Not a SLEAP .csv export (no frame_idx column).")
    nodes = [h[:-2] for h in low if h.endswith(".x") and h[:-2] + ".y" in low]
    rows = [r for r in csv.reader(lines[1:]) if r]
    fi = low.index("frame_idx")
    ti = low.index("track") if "track" in low else None
    tracks = []
    for r in rows:
        t = r[ti] if ti is not None else ""
        if t not in tracks:
            tracks.append(t)
    frames_all = np.array([int(float(r[fi])) for r in rows]) if rows else np.zeros(0, int)
    nf = int(frames_all.max()) + 1 if len(frames_all) else 0
    nt, nn = len(tracks) or 1, len(nodes)
    x = np.full((nf, nt * nn), np.nan)
    y = np.full_like(x, np.nan)
    p = np.full_like(x, np.nan)

    def num(s):
        try:
            return float(s)
        except ValueError:
            return np.nan
    cx = [low.index(n + ".x") for n in nodes]
    cy = [low.index(n + ".y") for n in nodes]
    cs = [low.index(n + ".score") if n + ".score" in low else None for n in nodes]
    for r, fr in zip(rows, frames_all):
        a = tracks.index(r[ti] if ti is not None else "")
        for b in range(nn):
            t = a * nn + b
            x[fr, t] = num(r[cx[b]]); y[fr, t] = num(r[cy[b]])
            if cs[b] is not None:
                p[fr, t] = num(r[cs[b]])
    inds = [t or f"track_{i}" for i, t in enumerate(tracks)] if nt > 1 else [""]
    return Dataset(path=Path(path), fmt="sleap-csv", individuals=inds, bodyparts=nodes, x=x, y=y, p=p,
                   frames=np.arange(nf, dtype=np.int64), scorer="SLEAP")


# ============================================================================ YOLO pose
_YOLO_NAME = re.compile(r"^(.*)_(\d+)\.txt$")


def yolo_groups(folder: Path) -> dict:
    """{video stem: [(frame, file), ...]} for a folder of YOLO label files."""
    out = {}
    try:
        for e in os.scandir(folder):
            m = _YOLO_NAME.match(e.name)
            if m and e.is_file():
                out.setdefault(m.group(1), []).append((int(m.group(2)), e.name))
    except OSError:
        pass
    return out


def read_yolo(folder: Path, stem: str, size=None) -> Dataset:
    files = sorted(yolo_groups(folder).get(stem, []))
    if not files:
        raise ReadError("No YOLO label files found.")
    k = None
    dets = {}
    for fr, name in files:
        for line in (folder / name).read_text(errors="replace").splitlines():
            v = line.split()
            if len(v) < 8:
                continue
            vals = [float(a) for a in v]
            rest = len(vals) - 5
            if k is None:
                k = rest // 3 if rest % 3 == 0 else (rest // 2 if rest % 2 == 0 else (rest - 1) // 3)
            dets.setdefault(fr, []).append(vals)
    if not k:
        raise ReadError("The YOLO label files contain no keypoints.")
    ndim = 3 if any(len(d) - 5 >= 3 * k for ds in dets.values() for d in ds) else 2
    maxi = max(len(v) for v in dets.values())
    first = files[0][0]
    nf = files[-1][0] - min(first, 1) + 1
    off = min(first, 1)                       # Ultralytics numbers video frames from 1
    names = COCO17 if k == 17 else [f"kp{i}" for i in range(k)]
    inds = [f"instance_{i}" for i in range(maxi)] if maxi > 1 else [""]
    x = np.full((nf, len(inds) * k), np.nan)
    y = np.full_like(x, np.nan)
    p = np.full_like(x, np.nan)
    W, H = size if size else (1.0, 1.0)
    for fr, lst in dets.items():
        r = fr - off
        lst = sorted(lst, key=lambda d: -(d[5 + 3 * k] if len(d) > 5 + ndim * k else 0))   # by box confidence
        for a, d in enumerate(lst):
            kp = np.array(d[5:5 + ndim * k]).reshape(k, ndim)
            x[r, a * k:(a + 1) * k] = kp[:, 0] * W
            y[r, a * k:(a + 1) * k] = kp[:, 1] * H
            if ndim == 3:
                p[r, a * k:(a + 1) * k] = kp[:, 2]
    ds = Dataset(path=folder / f"{stem}_*.txt", fmt="yolo", individuals=inds, bodyparts=names, x=x, y=y, p=p,
                 frames=np.arange(nf, dtype=np.int64), scorer="YOLO")
    ds.meta.update(stem=stem, folder=str(folder), normalized=size is None, offset=off)
    if size is None:
        ds.notes.append("YOLO coordinates are relative (0–1): the video was not found, so they are shown unscaled.")
    if maxi > 1:
        ds.notes.append("YOLO detections have no identities: instances are ordered by confidence in each frame.")
    if k == 17:
        ds.skeleton = COCO17_SKELETON
    return ds


# ============================================================================ generic table (also Anipose 3D)
_XY = re.compile(r"^(.*?)[\s_.:-]*(x|y|z)$", re.I)
_P = re.compile(r"^(.*?)[\s_.:-]*(likelihood|score|conf|confidence|prob|probability|p)$", re.I)
_FRAME = {"frame", "frames", "frame_idx", "frame_index", "frameindex", "index", "frame_number", "frame_no", "fnum", ""}
_ANIPOSE_SKIP = re.compile(r"^(M_\d\d|center_\d)$")


def generic_columns(hdr: list[str]):
    low = [h.strip() for h in hdr]
    parts = {}
    for j, h in enumerate(low):
        if _ANIPOSE_SKIP.match(h):
            continue
        m = _XY.match(h)
        if m:
            parts.setdefault(m.group(1).rstrip(" _.:-") or "point", {})[m.group(2).lower()] = j
    for j, h in enumerate(low):
        m = _P.match(h)
        if m:
            b = m.group(1).rstrip(" _.:-") or "point"
            if b in parts:
                parts[b]["p"] = j
    parts = {b: d for b, d in parts.items() if "x" in d and "y" in d}
    fcol = next((j for j, h in enumerate(low) if h.lower() in _FRAME), None)
    return parts, fcol


def _is_anipose(hdr) -> bool:
    low = {h.strip() for h in hdr}
    return any(h.endswith("_z") for h in low) and (any(h.endswith("_ncams") or h.endswith("_error") for h in low) or "fnum" in low)


def read_generic(path: Path) -> Dataset:
    lines = _read_lines(path)
    delim = "\t" if lines and lines[0].count("\t") > lines[0].count(",") else ","
    if delim == "\t":
        lines = [l.replace("\t", ",") for l in lines]
    hdr = _split(lines[0])
    parts, fcol = generic_columns(hdr)
    if not parts:
        raise ReadError("No x / y columns found (expected names like nose_x, nose_y).")
    body = [l for l in lines[1:] if l.strip()]
    used = sorted({j for d in parts.values() for j in d.values()} | ({fcol} if fcol is not None else set()))
    vals = _num_block(body, usecols=used)
    col = {j: vals[:, i] for i, j in enumerate(used)}
    bps = list(parts)
    n = len(body)

    def stack(k, fill=np.nan):
        if not n:
            return np.zeros((0, len(bps)))
        return np.column_stack([col[parts[b][k]] if k in parts[b] else np.full(n, fill) for b in bps])
    x, y, p = stack("x"), stack("y"), stack("p")
    has_z = all("z" in parts[b] for b in bps)
    z = stack("z") if has_z else None
    frames = _frames_from_index(col[fcol], n) if fcol is not None and n else np.arange(n)
    anipose = _is_anipose(hdr)
    ds = Dataset(path=Path(path), fmt="anipose" if anipose else "generic", individuals=[""], bodyparts=bps, x=x, y=y, p=p,
                 frames=frames, z=z, scorer="Anipose" if anipose else "")
    ds.meta.update(columns=hdr, parts=parts)
    if anipose:
        ds.notes.append("Anipose 3D data: the points are shown in 3D space (choose the view: top x–y, side x–z or y–z). "
                        "The 'score' column is used as likelihood.")
        ds.meta["coord_unit"] = "mm"
    return ds


# ============================================================================ DANNCE (3D, .mat)
def _loadmat(path: Path) -> dict:
    """MATLAB file: v5 with scipy, v7.3 (HDF5) with h5py. Only numeric arrays are kept."""
    try:
        from scipy.io import loadmat
        d = loadmat(str(path), squeeze_me=False)
        return {k: np.asarray(v) for k, v in d.items() if not k.startswith("__") and isinstance(v, np.ndarray)
                and v.dtype.kind in "fiub"}
    except NotImplementedError:                       # v7.3
        import h5py
        out = {}
        with h5py.File(path, "r") as f:
            for k, v in f.items():
                if isinstance(v, h5py.Dataset) and v.dtype.kind in "fiub":
                    out[k] = np.asarray(v[()]).T          # MATLAB stores column-major
        return out


def read_dannce(path: Path) -> Dataset:
    d = _loadmat(path)
    pred = d.get("pred")
    if pred is None or pred.ndim != 3:
        raise ReadError("Not a DANNCE prediction file (no 'pred' array).")
    if pred.shape[1] != 3 and pred.shape[2] == 3:
        pred = np.transpose(pred, (0, 2, 1))                  # -> frames, 3, joints
    if pred.shape[1] != 3:
        raise ReadError(f"Unexpected shape of 'pred' {pred.shape} in the DANNCE file.")
    n, _, k = pred.shape
    pm = d.get("p_max")
    p = np.asarray(pm, dtype=float).reshape(n, k) if pm is not None and pm.size == n * k else np.full((n, k), np.nan)
    sid = d.get("sampleID")
    frames = np.arange(n, dtype=np.int64)
    if sid is not None and sid.size == n:
        f = np.asarray(sid, dtype=float).ravel()
        if np.isfinite(f).all() and (np.diff(f) > 0).all():
            frames = f.astype(np.int64)
    names, edges = _dannce_names(path, k)
    ds = Dataset(path=Path(path), fmt="dannce", individuals=[""], bodyparts=names, x=pred[:, 0, :].astype(float),
                 y=pred[:, 1, :].astype(float), z=pred[:, 2, :].astype(float), p=p, frames=frames, scorer="DANNCE",
                 skeleton=edges)
    ds.meta["coord_unit"] = "mm"
    ds.notes.append("DANNCE 3D data: the points are shown in 3D space (choose the view: top x–y, side x–z or y–z)."
                    + ("" if names[0] != "joint_0" else " Joint names are not stored in the file: put a skeleton .mat "
                       "(with joint_names and joints_idx) next to it to get them."))
    if pm is not None:
        ds.notes.append("'p_max' (the network's peak confidence) is used as likelihood – its scale differs from DeepLabCut's.")
    return ds


def _dannce_names(path: Path, k: int):
    """Joint names and edges from a DANNCE / Label3D skeleton .mat next to the file (or one folder up)."""
    for d in (path.parent, path.parent.parent):
        for f in sorted(d.glob("*.mat")):
            if f == path or f.stat().st_size > 2_000_000:
                continue
            try:
                from scipy.io import loadmat
                m = loadmat(str(f), squeeze_me=True)
            except Exception:  # noqa: BLE001
                continue
            jn = m.get("joint_names")
            if jn is None or len(np.atleast_1d(jn)) != k:
                continue
            names = [str(np.asarray(j).squeeze()) for j in np.atleast_1d(jn)]
            edges = []
            ji = m.get("joints_idx")
            if ji is not None:
                for a, b in np.atleast_2d(ji):
                    if 1 <= int(a) <= k and 1 <= int(b) <= k:
                        edges.append([names[int(a) - 1], names[int(b) - 1]])
            return names, edges
    return [f"joint_{i}" for i in range(k)], []


# ============================================================================ Facemap
def read_facemap(path: Path) -> Dataset:
    """Facemap keypoints: <video>_FacemapPose.h5 with groups Facemap/<bodypart>/{x, y, likelihood}."""
    import h5py
    with h5py.File(path, "r") as f:
        if "Facemap" not in f:
            raise ReadError("Not a Facemap pose file (no 'Facemap' group).")
        g = f["Facemap"]
        bps = [b for b in g.keys() if isinstance(g[b], h5py.Group) and "x" in g[b] and "y" in g[b]]
        if not bps:
            raise ReadError("The Facemap file contains no keypoints.")
        cols = {b: (np.asarray(g[b]["x"][()], float), np.asarray(g[b]["y"][()], float),
                    np.asarray(g[b]["likelihood"][()], float) if "likelihood" in g[b] else None) for b in bps}
    # Facemap's own order of the face keypoints when they are all there
    order = ["eye(back)", "eye(bottom)", "eye(front)", "eye(top)", "lowerlip", "mouth", "nose(bottom)", "nose(r)",
             "nose(tip)", "nose(top)", "nosebridge", "paw", "whisker(I)", "whisker(III)", "whisker(II)"]
    bps.sort(key=lambda b: order.index(b) if b in order else len(order))
    n = max(len(v[0]) for v in cols.values())
    x = np.full((n, len(bps)), np.nan); y = np.full_like(x, np.nan); p = np.full_like(x, np.nan)
    for j, b in enumerate(bps):
        cx, cy, cp = cols[b]
        x[:len(cx), j] = cx; y[:len(cy), j] = cy
        if cp is not None:
            p[:len(cp), j] = cp
    ds = Dataset(path=Path(path), fmt="facemap", individuals=[""], bodyparts=bps, x=x, y=y, p=p,
                 frames=np.arange(n, dtype=np.int64), scorer="Facemap")
    have = set(bps)
    ds.skeleton = [e for e in [["eye(back)", "eye(top)"], ["eye(top)", "eye(front)"], ["eye(front)", "eye(bottom)"],
                               ["eye(bottom)", "eye(back)"], ["nose(tip)", "nose(top)"], ["nose(tip)", "nose(bottom)"],
                               ["nose(top)", "nosebridge"], ["nose(tip)", "nose(r)"], ["mouth", "lowerlip"]]
                   if e[0] in have and e[1] in have]
    return ds


# ============================================================================ MMPose
def read_mmpose(path: Path) -> Dataset:
    """MMPose inferencer output for a video (pred_out_dir): [{"frame_id": i, "instances": [{"keypoints": [[x, y], …],
    "keypoint_scores": […], "bbox_score": …}, …]}, …] – or one image's list of instances."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ReadError(f"Could not read the MMPose .json ({exc}).") from exc
    names = None
    if isinstance(data, dict):                             # older demo scripts: {"meta_info": …, "instance_info": […]}
        mi = data.get("meta_info") or {}
        kid = mi.get("keypoint_id2name")
        if isinstance(kid, dict):
            names = [kid[str(i)] if str(i) in kid else kid.get(i, f"kp{i}") for i in range(len(kid))]
        data = data.get("instance_info") or []
    if not isinstance(data, list) or not data:
        raise ReadError("The MMPose file contains no predictions.")
    if isinstance(data[0], dict) and "keypoints" in data[0]:  # a single image
        data = [{"frame_id": 0, "instances": data}]
    fr = [int(d.get("frame_id", i)) for i, d in enumerate(data)]
    k = 0
    maxi = 1
    ndim = 2
    for d in data:
        inst = d.get("instances") or []
        maxi = max(maxi, len(inst))
        for it in inst:
            kp = it.get("keypoints") or []
            if kp:
                k = max(k, len(kp)); ndim = max(ndim, len(kp[0]))
    if not k:
        raise ReadError("The MMPose file contains no keypoints.")
    off = min(fr)
    nf = max(fr) - off + 1
    if names is None or len(names) != k:
        names = COCO17 if k == 17 else [f"kp{i}" for i in range(k)]
    inds = [f"instance_{i}" for i in range(maxi)] if maxi > 1 else [""]
    x = np.full((nf, len(inds) * k), np.nan); y = np.full_like(x, np.nan); p = np.full_like(x, np.nan)
    z = np.full_like(x, np.nan) if ndim == 3 else None
    for f0, d in zip(fr, data):
        r = f0 - off
        inst = sorted(d.get("instances") or [], key=lambda it: -float(it.get("bbox_score") or np.mean(it.get("keypoint_scores") or [0])))
        for a, it in enumerate(inst):
            kp = np.asarray(it.get("keypoints") or [], dtype=float)
            if kp.ndim != 2 or not len(kp):
                continue
            x[r, a * k:a * k + len(kp)] = kp[:, 0]; y[r, a * k:a * k + len(kp)] = kp[:, 1]
            if z is not None and kp.shape[1] > 2:
                z[r, a * k:a * k + len(kp)] = kp[:, 2]
            sc = it.get("keypoint_scores")
            if sc:
                p[r, a * k:a * k + len(sc)] = np.asarray(sc, dtype=float).ravel()[:k]
    ds = Dataset(path=Path(path), fmt="mmpose", individuals=inds, bodyparts=names, x=x, y=y, p=p, z=z,
                 frames=np.arange(off, off + nf, dtype=np.int64), scorer="MMPose")
    if k == 17:
        ds.skeleton = COCO17_SKELETON
    if maxi > 1:
        ds.notes.append("MMPose detections have no identities: instances are ordered by confidence in each frame.")
    if z is not None:
        ds.notes.append("MMPose 3D keypoints: the points are shown in 3D space (choose the view).")
    return ds


# ============================================================================ idtracker.ai and TRex (one point per animal)
def read_idtracker(path: Path) -> Dataset:
    """idtracker.ai trajectories: trajectories.h5 / .npy (dict) / trajectories.csv (time, x1, y1, x2, y2…)
    / trajectories_tidy.csv (frame, time, individual, x, y, probability). Positions in pixels."""
    path = Path(path)
    ext = path.suffix.lower()
    attrs = {}
    prob = None
    if ext in (".h5", ".hdf5"):
        import h5py
        with h5py.File(path, "r") as f:
            if "trajectories" not in f:
                raise ReadError("Not an idtracker.ai trajectories file.")
            tr = np.asarray(f["trajectories"][()], float)
            if "id_probabilities" in f:
                prob = np.asarray(f["id_probabilities"][()], float)
            for k, v in f.attrs.items():
                attrs[k] = v
    elif ext == ".npy":
        d = _load_npy_dict(path)
        tr = np.asarray(d["trajectories"], float)
        prob = np.asarray(d["id_probabilities"], float) if d.get("id_probabilities") is not None else None
        attrs = {k: v for k, v in d.items() if k not in ("trajectories", "id_probabilities")}
    else:
        lines = _read_lines(path)
        hdr = [h.strip() for h in _split(lines[0])]
        body = [l for l in lines[1:] if l.strip()]
        if "individual" in hdr and "x" in hdr:             # tidy
            rows = [r for r in csv.reader(body)]
            fi, ii, xi, yi = hdr.index("frame"), hdr.index("individual"), hdr.index("x"), hdr.index("y")
            pi = hdr.index("probability") if "probability" in hdr else None
            ids = sorted({r[ii] for r in rows}, key=lambda s: (len(s), s))
            nf = max(int(float(r[fi])) for r in rows) + 1
            tr = np.full((nf, len(ids), 2), np.nan)
            prob = np.full((nf, len(ids)), np.nan)
            for r in rows:
                f0, a = int(float(r[fi])), ids.index(r[ii])
                tr[f0, a] = [_num(r[xi]), _num(r[yi])]
                if pi is not None:
                    prob[f0, a] = _num(r[pi])
            attrs["identities_labels"] = ids
        else:
            xs = [(int(m.group(1)), j) for j, h in enumerate(hdr) if (m := re.match(r"^x(\d+)$", h))]
            ys = {int(m.group(1)): j for j, h in enumerate(hdr) if (m := re.match(r"^y(\d+)$", h))}
            xs = [(a, j) for a, j in sorted(xs) if a in ys]
            if not xs:
                raise ReadError("No x1, y1, … columns found.")
            used = [j for _, j in xs] + [ys[a] for a, _ in xs]
            vals = _num_block(body, usecols=used)
            na = len(xs)
            tr = np.stack([vals[:, :na], vals[:, na:]], axis=2)
            pf = path.parent / "id_probabilities.csv"
            if pf.exists():
                try:
                    pl = [l for l in _read_lines(pf)[1:] if l.strip()]
                    pv = _num_block(pl, usecols=range(1, na + 1))
                    if pv.shape == (tr.shape[0], na):
                        prob = pv
                except ReadError:
                    pass
            aj = path.parent / "attributes.json"
            if aj.exists():
                try:
                    attrs = json.loads(aj.read_text(encoding="utf-8"))
                except ValueError:
                    pass
    if tr.ndim != 3 or tr.shape[2] != 2:
        raise ReadError(f"Unexpected shape of the trajectories {tr.shape}.")
    nf, na, _ = tr.shape
    if prob is not None:
        prob = prob.reshape(nf, -1)[:, :na] if prob.size >= nf * na else None
    labels = attrs.get("identities_labels")
    try:
        labels = [str(l.decode() if isinstance(l, bytes) else l) for l in labels] if labels is not None else None
    except TypeError:
        labels = None
    inds = [f"id{l}" if str(l).isdigit() else str(l) for l in labels] if labels and len(labels) == na else \
        [f"id{i + 1}" for i in range(na)]
    if na == 1:
        inds = [""]
    ds = Dataset(path=path, fmt="idtracker", individuals=inds, bodyparts=["centroid"], x=tr[:, :, 0].copy(),
                 y=tr[:, :, 1].copy(), p=prob.copy() if prob is not None else np.full((nf, na), np.nan),
                 frames=np.arange(nf, dtype=np.int64), scorer="idtracker.ai")
    fps = attrs.get("frames_per_second")
    try:
        ds.meta["fps"] = float(np.asarray(fps).ravel()[0]) if fps is not None else None
    except (TypeError, ValueError, IndexError):
        pass
    vp = attrs.get("video_paths")
    if vp is not None:
        try:
            v0 = np.asarray(vp).ravel()[0]
            ds.meta["video_path"] = v0.decode() if isinstance(v0, bytes) else str(v0)
        except IndexError:
            pass
    ds.notes.append("idtracker.ai tracks one point per animal (its centre). The likelihood is the identity probability.")
    return ds


class _NpyUnpickler(pickle.Unpickler):
    """idtracker.ai's trajectories.npy is a pickled dict of numpy arrays: allow numpy arrays and plain types only."""
    OK = {("numpy.core.multiarray", "_reconstruct"), ("numpy._core.multiarray", "_reconstruct"), ("numpy", "ndarray"),
          ("numpy", "dtype"), ("numpy.core.multiarray", "scalar"), ("numpy._core.multiarray", "scalar"),
          ("builtins", "dict"), ("builtins", "list"), ("builtins", "tuple"), ("builtins", "set"),
          ("collections", "OrderedDict"), ("pathlib", "PosixPath"), ("pathlib", "WindowsPath"), ("pathlib", "Path"),
          ("pathlib._local", "PosixPath"), ("pathlib._local", "WindowsPath"), ("_codecs", "encode")}

    def find_class(self, module, name):
        if (module, name) in self.OK:
            return super().find_class(module, name)
        raise ReadError(f"Unexpected content in the .npy file ({module}.{name}).")


def _load_npy_dict(path: Path) -> dict:
    with open(path, "rb") as f:
        version = np.lib.format.read_magic(f)
        shape, _, dtype = (np.lib.format.read_array_header_1_0(f) if version == (1, 0)
                           else np.lib.format.read_array_header_2_0(f))
        if dtype != np.dtype(object):
            raise ReadError("This .npy file is not an idtracker.ai trajectories dictionary.")
        obj = _NpyUnpickler(f, encoding="latin1").load()
    if isinstance(obj, np.ndarray) and obj.shape == ():
        obj = obj.item()
    if not isinstance(obj, dict) or "trajectories" not in obj:
        raise ReadError("This .npy file is not an idtracker.ai trajectories dictionary.")
    return obj


_TREX_NAME = re.compile(r"^(.*)_([A-Za-z]+)(\d+)\.(npz|csv)$")


def trex_groups(folder: Path) -> dict:
    """{(video stem, prefix): [(id, file), …]} for TRex exports (<video>_fish0.npz, <video>_fish1.npz…)."""
    out = {}
    try:
        for e in os.scandir(folder):
            m = _TREX_NAME.match(e.name)
            if m and e.is_file():
                out.setdefault((m.group(1), m.group(2), m.group(4)), []).append((int(m.group(3)), e.name))
    except OSError:
        pass
    return out


def _is_trex_npz(path: Path) -> bool:
    try:
        with np.load(path, allow_pickle=False) as z:
            return "X" in z.files and "Y" in z.files and "frame" in z.files
    except Exception:  # noqa: BLE001
        return False


def _is_trex_csv(path: Path) -> bool:
    try:
        with open(path, encoding="utf-8-sig", errors="replace") as f:
            h = [c.strip() for c in next(csv.reader([f.readline()]))]
        return "X" in h and "Y" in h and "frame" in h
    except (OSError, StopIteration):
        return False


def read_trex(folder: Path, stem: str, prefix: str = "fish", ext: str = "npz") -> Dataset:
    """TRex: one file per individual. X/Y are the head (or centre) position; TRex writes them in cm when
    cm_per_pixel is known – they are turned back into pixels with it. Missing = infinity."""
    files = sorted(trex_groups(folder).get((stem, prefix, ext), []))
    if not files:
        raise ReadError("No TRex files found.")
    per, cmpp = [], None
    for ident_, name in files:
        f = folder / name
        if ext == "npz":
            with np.load(f, allow_pickle=False) as z:
                d = {k: np.asarray(z[k]) for k in z.files if z[k].ndim <= 1}
        else:
            lines = _read_lines(f)
            hdr = [h.strip() for h in _split(lines[0])]
            body = [l for l in lines[1:] if l.strip()]
            want = [j for j, h in enumerate(hdr) if h in ("X", "Y", "X#wcentroid", "Y#wcentroid", "frame", "missing", "cm_per_pixel")]
            v = _num_block([l.replace("inf", "nan") for l in body], usecols=want)
            d = {hdr[j]: v[:, i] for i, j in enumerate(want)}
        if "cm_per_pixel" in d and np.size(d["cm_per_pixel"]):
            c = float(np.ravel(d["cm_per_pixel"])[0])
            if c > 0:
                cmpp = c
        per.append((ident_, d))
    allf = np.concatenate([np.asarray(d["frame"], float) for _, d in per])
    allf = allf[np.isfinite(allf)]
    f0, f1 = int(allf.min()), int(allf.max())
    nf = f1 - f0 + 1
    use_c = all("X#wcentroid" in d for _, d in per)
    bps = ["head", "centroid"] if use_c else ["head"]
    na = len(per)
    x = np.full((nf, na * len(bps)), np.nan); y = np.full_like(x, np.nan)
    for a, (_, d) in enumerate(per):
        fr = np.asarray(d["frame"], float)
        ok = np.isfinite(fr)
        r = fr[ok].astype(int) - f0
        for b, (kx, ky) in enumerate([("X", "Y"), ("X#wcentroid", "Y#wcentroid")][:len(bps)]):
            vx, vy = np.asarray(d[kx], float)[ok], np.asarray(d[ky], float)[ok]
            vx[~np.isfinite(vx)] = np.nan; vy[~np.isfinite(vy)] = np.nan
            if "missing" in d:
                miss = np.asarray(d["missing"], float)[ok] > 0
                vx[miss] = np.nan; vy[miss] = np.nan
            if cmpp:
                vx, vy = vx / cmpp, vy / cmpp
            x[r, a * len(bps) + b] = vx; y[r, a * len(bps) + b] = vy
    inds = [f"{prefix}{i}" for i, _ in per] if na > 1 else [""]
    ds = Dataset(path=folder / f"{stem}_{prefix}*.{ext}", fmt="trex", individuals=inds, bodyparts=bps, x=x, y=y,
                 p=np.full_like(x, np.nan), frames=np.arange(f0, f0 + nf, dtype=np.int64), scorer="TRex",
                 skeleton=[["centroid", "head"]] if use_c else [])
    ds.meta.update(stem=stem, folder=str(folder), prefix=prefix, ext=ext, cm_per_pixel=cmpp)
    ds.notes.append("TRex tracks the head and the centre of each animal." +
                    (f" Positions were in cm and are shown in pixels (cm_per_pixel {cmpp:g})." if cmpp else
                     " The files don't say cm_per_pixel: positions are used as they are."))
    return ds


def _num(s) -> float:
    try:
        return float(s)
    except (TypeError, ValueError):
        return np.nan


# ============================================================================ NWB (ndx-pose)
def read_nwb(path: Path) -> Dataset:
    """NWB file with the ndx-pose extension: every PoseEstimation is one animal, every PoseEstimationSeries a point."""
    import h5py
    groups = []
    with h5py.File(path, "r") as f:
        def visit(name, obj):
            if isinstance(obj, h5py.Group) and _txt(obj.attrs.get("neurodata_type", "")) == "PoseEstimation":
                groups.append(name)
        f.visititems(visit)
        if not groups:
            raise ReadError("This NWB file has no pose estimation data (ndx-pose).")
        animals = []
        for gname in groups:
            g = f[gname]
            series = {}
            for k, v in g.items():
                if isinstance(v, h5py.Group) and _txt(v.attrs.get("neurodata_type", "")) == "PoseEstimationSeries":
                    data = np.asarray(v["data"][()], float)
                    conv = float(v["data"].attrs.get("conversion", 1.0))
                    conf = np.asarray(v["confidence"][()], float) if "confidence" in v else None
                    if "timestamps" in v:
                        ts = np.asarray(v["timestamps"][()], float)
                        rate = None
                    else:
                        st = v["starting_time"]
                        rate = float(st.attrs.get("rate", 0)) or None
                        ts = float(st[()]) + np.arange(len(data)) / (rate or 1)
                    series[k] = (data * conv, conf, ts, rate, _txt(v["data"].attrs.get("unit", "")))
            sk_nodes, sk_edges = [], []
            skg = g.get("skeleton") if "skeleton" in g else None
            if skg is None and "nodes" in g:
                skg = g
            if skg is not None and "nodes" in skg:
                sk_nodes = [_txt(n) for n in skg["nodes"][()]]
                if "edges" in skg:
                    sk_edges = [[sk_nodes[int(a)], sk_nodes[int(b)]] for a, b in np.asarray(skg["edges"][()])
                                if int(a) < len(sk_nodes) and int(b) < len(sk_nodes)]
            vids = [_txt(v) for v in g["original_videos"][()]] if "original_videos" in g else []
            dims = np.asarray(g["dimensions"][()]).ravel().tolist() if "dimensions" in g else []
            scorer = _txt(g["scorer"][()]) if "scorer" in g else ""
            subj = gname.split("/")[-1]
            subj = subj[len("PoseEstimation_"):] if subj.startswith("PoseEstimation_") and len(subj) > 15 else subj
            animals.append((subj, series, sk_nodes, sk_edges, vids, dims, scorer))
    bps = []
    for _, series, nodes, *_ in animals:
        order = [n for n in nodes if n in series] + [k for k in series if k not in nodes]
        for b in order:
            if b not in bps:
                bps.append(b)
    # common time base: frames from the rate, or from the timestamps and their usual step
    any_s = next(iter(animals[0][1].values()))
    rate = any_s[3]
    allts = np.concatenate([s[2] for a in animals for s in a[1].values()])
    if not rate:
        d = np.diff(np.unique(allts))
        rate = 1.0 / float(np.median(d)) if len(d) else 1.0
    t0 = float(allts.min())
    nf = int(round((allts.max() - t0) * rate)) + 1
    na, nb = len(animals), len(bps)
    ndim = max(s[0].shape[1] if s[0].ndim == 2 else 1 for a in animals for s in a[1].values())
    x = np.full((nf, na * nb), np.nan); y = np.full_like(x, np.nan); p = np.full_like(x, np.nan)
    z = np.full_like(x, np.nan) if ndim == 3 else None
    for a, (_, series, *_r) in enumerate(animals):
        for b, bp in enumerate(bps):
            if bp not in series:
                continue
            data, conf, ts, _, _ = series[bp]
            r = np.clip(np.round((ts - t0) * rate).astype(int), 0, nf - 1)
            t = a * nb + b
            x[r, t] = data[:, 0]; y[r, t] = data[:, 1]
            if z is not None and data.shape[1] > 2:
                z[r, t] = data[:, 2]
            if conf is not None and len(conf) == len(r):
                p[r, t] = conf
    names = [a[0] for a in animals]
    if na > 1 and len(set(names)) == 1:
        names = [f"animal{i + 1}" for i in range(na)]
    ds = Dataset(path=Path(path), fmt="nwb", individuals=names if na > 1 else [""], bodyparts=bps, x=x, y=y, p=p, z=z,
                 frames=np.arange(nf, dtype=np.int64), scorer=animals[0][6] or "NWB", skeleton=animals[0][3])
    ds.meta.update(fps=rate, t0=t0, videos=animals[0][4], unit=any_s[4])
    if any_s[4] and any_s[4].lower() not in ("pixels", "pixel", "px"):
        ds.meta["coord_unit"] = any_s[4]
    return ds


def write_nwb(path: Path, ds: Dataset, x, y, p, z=None, fps=None, video=None, size=None, skeleton=None, source=""):
    """An NWB file with the cleaned data (ndx-pose): one PoseEstimation per animal, one series per body part.
    Needs the pynwb and ndx-pose packages."""
    try:
        from datetime import datetime, timezone
        import uuid as _uuid
        from pynwb import NWBFile, NWBHDF5IO
        from ndx_pose import PoseEstimation, PoseEstimationSeries, Skeleton, Skeletons
    except ImportError as exc:
        raise ReadError("Saving as NWB needs the packages pynwb and ndx-pose. Restart TrackKit with start.command / "
                        "start.bat to install them, or run: pip install pynwb ndx-pose") from exc
    nwb = NWBFile(session_description=f"Pose tracking cleaned with TrackKit ({ds.path.name})",
                  identifier=str(_uuid.uuid4()), session_start_time=datetime.now(timezone.utc),
                  source_script="TrackKit", source_script_file_name=source or "TrackKit")
    beh = nwb.create_processing_module(name="behavior", description="pose estimation (cleaned with TrackKit)")
    nb = len(ds.bodyparts)
    sk_edges = np.array([[ds.bodyparts.index(a), ds.bodyparts.index(b)] for a, b in (skeleton or [])
                         if a in ds.bodyparts and b in ds.bodyparts], dtype="uint8").reshape(-1, 2)
    skel = Skeleton(name="skeleton", nodes=list(ds.bodyparts), edges=sk_edges)
    beh.add(Skeletons(skeletons=[skel]))
    rate = float(fps) if fps else 30.0
    unit = ds.meta.get("coord_unit") or "pixels"
    t0 = float(ds.frames[0]) / rate
    for a, ind in enumerate(ds.individuals):
        series = []
        for b, bp in enumerate(ds.bodyparts):
            t = a * nb + b
            cols = [x[:, t], y[:, t]] + ([z[:, t]] if z is not None else [])
            conf = np.where(np.isfinite(p[:, t]), p[:, t], np.nan)
            kw = dict(name=bp, data=np.column_stack(cols), unit=unit,
                      reference_frame="(0, 0) is the top-left corner of the video; x to the right, y down" if z is None
                      else "3D coordinates as in the source file",
                      confidence=conf, confidence_definition="tracker likelihood; 0 = removed by cleaning, 1 = filled")
            if np.array_equal(ds.frames, np.arange(ds.frames[0], ds.frames[0] + ds.n)):
                kw.update(rate=rate, starting_time=t0)
            else:
                kw.update(timestamps=ds.frames / rate)
            series.append(PoseEstimationSeries(**kw))
        pe_kw = dict(name=f"PoseEstimation_{ind}" if ind else "PoseEstimation", pose_estimation_series=series,
                     description="Cleaned with TrackKit: see the report for every change.", scorer=ds.scorer or "",
                     source_software=FORMAT_NAMES.get(ds.fmt, ds.fmt), skeleton=skel)
        if video:
            pe_kw["original_videos"] = [str(video)]
            if size:
                pe_kw["dimensions"] = np.array([[int(size[0]), int(size[1])]], dtype="uint16")
        beh.add(PoseEstimation(**pe_kw))
    tmp = path.with_suffix(".partial.nwb")
    with NWBHDF5IO(str(tmp), "w") as io:
        io.write(nwb)
    os.replace(tmp, path)


# ============================================================================ detecting the format
def sniff(path: Path) -> str | None:
    """Format of a file, or None if it is not tracking data. Cheap: reads only the start."""
    ext = path.suffix.lower()
    if ext in (".csv", ".tsv", ".txt"):
        try:
            with open(path, "r", encoding="utf-8-sig", errors="replace") as f:
                head = [f.readline() for _ in range(4)]
        except OSError:
            return None
        h0 = head[0].strip().lower()
        if h0.startswith("scorer,") or h0.startswith("scorer\t"):
            return "dlc"
        if any(_is_coords_row(next(csv.reader([l]))) for l in head[1:4] if l.strip()):
            return "dlc"
        if "frame_idx" in h0 and ".x" in h0:
            return "sleap-csv"
        if ext != ".txt":
            cells = [c.strip() for c in next(csv.reader([head[0].replace("\t", ",")]))] if head[0] else []
            if "x1" in cells and "y1" in cells:
                return "idtracker"
            if {"frame", "individual", "x", "y"} <= set(cells) and "probability" in cells:
                return "idtracker"
            parts, _ = generic_columns(cells)
            if parts:
                return "anipose" if _is_anipose(cells) else "generic"
        return None
    if ext in (".h5", ".hdf5"):
        try:
            import h5py
            with h5py.File(path, "r") as f:
                if "tracks" in f and "node_names" in f:
                    return "sleap-h5"
                k = "df_with_missing" if "df_with_missing" in f else None
                if k and ("table" in f[k] or "block0_values" in f[k]):
                    return "dlc"
                if "Facemap" in f:
                    return "facemap"
                if "trajectories" in f and isinstance(f["trajectories"], h5py.Dataset) and f["trajectories"].ndim == 3:
                    return "idtracker"
        except Exception:  # noqa: BLE001 - not an h5 we know
            return None
        return None
    if ext == ".nwb":
        try:
            import h5py
            with h5py.File(path, "r") as f:
                found = []
                f.visititems(lambda n, o: found.append(n) if _txt(o.attrs.get("neurodata_type", "")) == "PoseEstimation" else None)
                return "nwb" if found else None
        except Exception:  # noqa: BLE001
            return None
    if ext == ".mat":
        try:
            from scipy.io import whosmat
            names = {w[0]: w[1] for w in whosmat(str(path))}
            return "dannce" if "pred" in names and len(names["pred"]) == 3 else None
        except NotImplementedError:
            try:
                import h5py
                with h5py.File(path, "r") as f:
                    return "dannce" if "pred" in f and f["pred"].ndim == 3 else None
            except Exception:  # noqa: BLE001
                return None
        except Exception:  # noqa: BLE001
            return None
    if ext == ".json":
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as f:
                head = f.read(4096)
        except OSError:
            return None
        if '"keypoints"' in head and ('"frame_id"' in head or '"instances"' in head or '"instance_info"' in head
                                       or '"keypoint_scores"' in head):
            return "mmpose"
        return None
    if ext == ".npy" and path.stem.startswith("trajectories"):
        try:
            with open(path, "rb") as f:
                np.lib.format.read_magic(f)
                hdr = f.read(200)
            return "idtracker" if b"'O'" in hdr or b"|O" in hdr else None
        except Exception:  # noqa: BLE001
            return None
    return None


# ============================================================================ Excel (.xlsx)
def _xlsx_col(ref: str) -> int:
    n = 0
    for ch in ref:
        if not ch.isalpha():
            break
        n = n * 26 + (ord(ch.upper()) - 64)
    return n - 1


def xlsx_rows(path: Path, max_rows: int = 5_000_000) -> list[list[str]]:
    """The first worksheet of an Excel .xlsx file as rows of text – read directly from the file (an .xlsx is a zip of
    XML), so no extra library is needed. Formulas give their last saved value."""
    import zipfile
    import xml.etree.ElementTree as ET
    ns = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
    rel_ns = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"
    try:
        z = zipfile.ZipFile(path)
    except zipfile.BadZipFile as exc:
        raise ReadError(f"{path.name} is not a valid .xlsx file.") from exc
    with z:
        names = set(z.namelist())
        shared = []
        if "xl/sharedStrings.xml" in names:
            root = ET.fromstring(z.read("xl/sharedStrings.xml"))
            for si in root.findall("m:si", ns):
                shared.append("".join(t.text or "" for t in si.iter("{%s}t" % ns["m"])))
        sheet = "xl/worksheets/sheet1.xml"
        try:                                           # the first sheet in the workbook's order
            wb = ET.fromstring(z.read("xl/workbook.xml"))
            first = wb.find("m:sheets/m:sheet", ns)
            rels = ET.fromstring(z.read("xl/_rels/workbook.xml.rels"))
            rid = first.get(rel_ns) if first is not None else None
            for r in rels:
                if r.get("Id") == rid:
                    t = r.get("Target").lstrip("/")
                    sheet = t if t.startswith("xl/") else "xl/" + t
        except (KeyError, ET.ParseError, AttributeError):
            pass
        if sheet not in names:
            raise ReadError(f"{path.name}: no worksheet found.")
        rows: dict[int, dict[int, str]] = {}
        for _, el in ET.iterparse(z.open(sheet)):
            if el.tag != "{%s}row" % ns["m"]:
                continue
            r = int(el.get("r", len(rows) + 1)) - 1
            cells = {}
            for k, c in enumerate(el.findall("m:c", ns)):
                col = _xlsx_col(c.get("r", "")) if c.get("r") else k
                t = c.get("t")
                if t == "inlineStr":
                    v = "".join(x.text or "" for x in c.iter("{%s}t" % ns["m"]))
                else:
                    ve = c.find("m:v", ns)
                    v = ve.text if ve is not None and ve.text is not None else ""
                    if t == "s" and v:
                        v = shared[int(v)]
                    elif t == "b":
                        v = "1" if v == "1" else "0"
                    elif t == "e":
                        v = ""
                cells[col] = v
            rows[r] = cells
            el.clear()
            if len(rows) > max_rows:
                break
    if not rows:
        raise ReadError(f"{path.name}: the first worksheet is empty.")
    width = max((max(c) + 1 for c in rows.values() if c), default=0)
    out = []
    for r in range(max(rows) + 1):
        c = rows.get(r, {})
        out.append([c.get(j, "") for j in range(width)])
    while out and not any(v.strip() for v in out[-1]):
        out.pop()
    return out


def _xlsx_as_csv(path: Path) -> Path:
    """An Excel file written as a .csv in a temporary folder, so the normal readers can read it."""
    import tempfile
    rows = xlsx_rows(path)
    d = Path(tempfile.mkdtemp(prefix="trackkit-xlsx-"))
    out = d / (path.stem + ".csv")
    with open(out, "w", encoding="utf-8", newline="") as f:
        csv.writer(f).writerows(rows)
    return out


def has_h5py() -> bool:
    try:
        import h5py  # noqa: F401
        return True
    except ImportError:
        return False


def read(path, fmt=None, video_size=None) -> Dataset:
    try:
        return _read(path, fmt, video_size)
    except ModuleNotFoundError as exc:
        raise ReadError(f"Opening this file needs the library '{exc.name}', which could not be installed on this computer "
                        "(usually: your Python version is too new for it). Start TrackKit with start.bat / start.command "
                        "again: it installs a suitable Python and the library.") from exc


def _read(path, fmt=None, video_size=None) -> Dataset:
    path = Path(path)
    if fmt == "yolo" or (fmt is None and path.name.endswith("_*.txt")):
        stem = path.name.rsplit("_*", 1)[0]
        return read_yolo(path.parent, stem, video_size)
    if fmt == "trex":
        m = re.match(r"^(.*)_([A-Za-z]+)\*\.(npz|csv)$", path.name)
        if not m:
            raise ReadError(f"{path.name}: not a TRex file set.")
        ds = read_trex(path.parent, m.group(1), m.group(2), m.group(3))
        return ds
    if path.suffix.lower() in (".xlsx", ".xlsm"):
        tmp = _xlsx_as_csv(path)
        try:
            ds = _read(tmp, None if fmt in (None, "excel") else fmt, video_size)
        except ReadError as exc:
            raise ReadError(str(exc).replace(tmp.name, path.name)) from exc
        finally:
            shutil.rmtree(tmp.parent, ignore_errors=True)
        ds.path = path
        return ds
    if path.suffix.lower() == ".xls":
        raise ReadError(f"{path.name} is an old Excel file (.xls). Save it as .xlsx or .csv in Excel and load that.")
    fmt = fmt or sniff(path)
    readers = {"sleap-h5": read_sleap_h5, "sleap-csv": read_sleap_csv, "generic": read_generic, "anipose": read_generic,
               "dannce": read_dannce, "facemap": read_facemap, "mmpose": read_mmpose, "idtracker": read_idtracker,
               "nwb": read_nwb}
    if fmt in ("dlc", "dlc-ma"):
        ds = read_dlc_h5(path) if path.suffix.lower() in (".h5", ".hdf5") else read_dlc_csv(path)
    elif fmt in readers:
        ds = readers[fmt](path)
    else:
        raise ReadError(f"{path.name}: format not recognised.")
    if ds.n == 0:
        raise ReadError(f"{path.name} contains no frames.")
    if not ds.skeleton and fmt in ("dlc", "dlc-ma"):
        ds.skeleton = find_dlc_skeleton(path, ds.bodyparts)
    return ds


def find_dlc_skeleton(path: Path, bodyparts) -> list:
    """The skeleton of the DeepLabCut project, if its config.yaml is in a folder above the data."""
    d = Path(path).parent
    for _ in range(4):
        cfg = d / "config.yaml"
        if cfg.exists():
            try:
                return _yaml_skeleton(cfg.read_text(errors="replace"), bodyparts)
            except Exception:  # noqa: BLE001
                return []
        if d.parent == d:
            break
        d = d.parent
    return []


def _yaml_skeleton(text: str, bodyparts) -> list:
    """Tiny reader for the 'skeleton:' list of a DeepLabCut config.yaml (no YAML library needed)."""
    lines = text.splitlines()
    try:
        i = next(k for k, l in enumerate(lines) if re.match(r"^skeleton:\s*$", l))
    except StopIteration:
        return []
    out, cur = [], []
    for l in lines[i + 1:]:
        if l and not l.startswith((" ", "-", "\t")):
            break
        m = re.match(r"^\s*-\s+-\s+(.+?)\s*$", l)
        if m:
            if len(cur) == 2:
                out.append(cur)
            cur = [m.group(1).strip("'\"")]
            continue
        m = re.match(r"^\s*-\s+(.+?)\s*$", l)
        if m and cur:
            cur.append(m.group(1).strip("'\""))
            if len(cur) == 2:
                out.append(cur); cur = []
    if len(cur) == 2:
        out.append(cur)
    return [e for e in out if e[0] in bodyparts and e[1] in bodyparts]


# ============================================================================ finding data + videos in a folder
def _walk(root: Path):
    root = Path(root)
    stack = [(root, 0)]
    while stack:
        d, depth = stack.pop()
        try:
            entries = sorted(os.scandir(d), key=lambda e: e.name.lower())
        except OSError:
            continue
        subdirs = []
        for e in entries:
            if e.name.startswith("."):
                continue
            if e.is_dir(follow_symlinks=False):
                if e.name not in SKIP_DIRS and depth < MAX_DEPTH:
                    subdirs.append((Path(e.path), depth + 1))
            elif e.is_file():
                yield Path(e.path), e
        stack.extend(reversed(subdirs))


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", s.lower())


def match_video(stem: str, videos: list[Path], near: Path) -> Path | None:
    """The video a tracking file belongs to: DeepLabCut / SLEAP / most tools start the file name with the
    video's name (video1DLC_resnet50_..., video1.predictions.analysis.h5). Longest matching name wins,
    a video in the same folder (or the folder above) before one further away."""
    best, score = None, (-1, -1)
    s = _norm(stem)
    for v in videos:
        vs = _norm(v.stem)
        if not vs or not s.startswith(vs):
            continue
        rest = stem[len(v.stem):] if stem.lower().startswith(v.stem.lower()) else ""
        if rest and rest[0].isdigit() and v.stem[-1:].isdigit():
            continue                                  # video1 must not match video10DLC...
        try:
            dist = 0 if v.parent == near else 1 if v.parent == near.parent or near.parent == v.parent.parent \
                or v.parent.parent == near else 2
        except Exception:  # noqa: BLE001
            dist = 2
        sc = (len(vs), -dist)
        if sc > score:
            best, score = v, sc
    if best is None:                          # SLEAP: labels.v001.000_<video>.analysis.h5
        for v in videos:
            if _norm(v.stem) and _norm(v.stem) in s and len(_norm(v.stem)) >= 4:
                return v
    return best


def scan(folder, single_file=None) -> dict:
    """Find tracking files and videos. Returns {"datasets": [...], "videos": [...], "skipped": [...]}."""
    folder = Path(folder)
    videos, cands, skipped, yolo_dirs, trex_seen = [], [], [], set(), set()
    h5ok = has_h5py()
    files = [(Path(single_file), None)] if single_file else list(_walk(folder))
    if single_file:
        videos = [p for p, _ in _walk(Path(single_file).parent) if p.suffix.lower() in VIDEO_EXTS]
    for p, e in files:
        ext = p.suffix.lower()
        if ext in VIDEO_EXTS:
            videos.append(p)
        elif ext == ".slp":
            skipped.append({"path": str(p), "why": "SLEAP project file: export it with File → Export Analysis HDF5, "
                                                   "then open the .h5 here."})
        elif ext == ".txt" and _YOLO_NAME.match(p.name):
            yolo_dirs.add(p.parent)
        elif ext in (".npz", ".csv") and _TREX_NAME.match(p.name) and (p.parent, p.suffix) not in trex_seen \
                and (_is_trex_npz(p) if ext == ".npz" else _is_trex_csv(p)):
            trex_seen.add((p.parent, p.suffix))
        elif ext in (".npz", ".csv") and (p.parent, p.suffix) in trex_seen and _TREX_NAME.match(p.name):
            continue
        elif ext in (".h5", ".hdf5", ".nwb") and not h5ok:
            skipped.append({"path": str(p), "why": "needs the library h5py, which is not installed – start TrackKit again "
                                                   "with start.bat / start.command to install it."})
        elif ext in (".csv", ".tsv", ".h5", ".hdf5", ".nwb", ".mat", ".json", ".npy"):
            if p.name.endswith(("_meta.pickle", "_full.pickle")):
                continue
            fmt = sniff(p)
            if fmt:
                cands.append((p, fmt))
    # TRex: files of a set seen before the first one was recognised (sorted names) – drop them from the candidates
    cands = [(p, f) for p, f in cands if not ((p.parent, p.suffix) in trex_seen and _TREX_NAME.match(p.name))]
    # idtracker.ai writes the same trajectories in several formats: keep one (h5 > npy > csv)
    idt = {}
    for p, fmt in cands:
        if fmt == "idtracker":
            key = p.parent.parent if p.parent.name == "trajectories_csv" else p.parent
            idt.setdefault(key, []).append(p)
    drop = set()
    for key, lst in idt.items():
        lst.sort(key=lambda q: {".h5": 0, ".hdf5": 0, ".npy": 1}.get(q.suffix.lower(), 2 if "tidy" not in q.name else 3))
        drop |= set(lst[1:])
    cands = [(p, f) for p, f in cands if p not in drop]
    # the same data saved twice (DeepLabCut writes .h5 and, optionally, .csv): keep one, the .csv
    by_stem = {}
    for p, fmt in cands:
        by_stem.setdefault((p.parent, p.stem), []).append((p, fmt))
    out = []
    for (parent, stem), lst in by_stem.items():
        lst.sort(key=lambda t: 0 if t[0].suffix.lower() == ".csv" else 1)
        p, fmt = lst[0]
        v = match_video(_video_hint(p, fmt), videos, parent)
        out.append(_entry(folder, p, fmt, v, [str(q) for q, _ in lst[1:]]))
    for d, ext in sorted(trex_seen):
        for (stem, prefix, e) in trex_groups(d):
            if "." + e != ext.lower():
                continue
            first = d / sorted(trex_groups(d)[(stem, prefix, e)])[0][1]
            if not (_is_trex_npz(first) if e == "npz" else _is_trex_csv(first)):
                continue
            v = match_video(stem, videos, d.parent if d.name == "data" else d)
            out.append(_entry(folder, d / f"{stem}_{prefix}*.{e}", "trex", v, []))
    for d in sorted(yolo_dirs):
        for stem in yolo_groups(d):
            v = match_video(stem, videos, d.parent)
            out.append(_entry(folder, d / f"{stem}_*.txt", "yolo", v, []))
    # filtered and unfiltered predictions of one video: both listed, the filtered one marked
    out.sort(key=lambda d: (d["video"] or "~", d["rel"].lower()))
    used = {d["video"] for d in out if d["video"]}
    lonely = [str(v) for v in videos if str(v) not in used]
    return {"datasets": out, "videos": [str(v) for v in videos], "videos_without_data": lonely, "skipped": skipped}


def _video_hint(p: Path, fmt: str) -> str:
    """The name to match a video with: the file name, or for idtracker.ai the session folder (session_<video>)."""
    if fmt == "idtracker":
        for d in (p.parent, p.parent.parent, p.parent.parent.parent):
            if d.name.startswith("session_"):
                return d.name[len("session_"):]
    if fmt == "facemap" and p.stem.endswith("_FacemapPose"):
        return p.stem[: -len("_FacemapPose")]
    return p.stem


def _entry(root: Path, p: Path, fmt: str, video: Path | None, also: list) -> dict:
    try:
        rel = str(p.relative_to(root))
    except ValueError:
        rel = p.name
    label = video.stem if video else re.split(r"DLC_|\.predictions|\.analysis|_FacemapPose", p.stem)[0]
    if not video and fmt == "idtracker":
        label = _video_hint(p, fmt) if _video_hint(p, fmt) != p.stem else p.parent.parent.name
    if not video and fmt == "trex":
        label = p.name.split("_", 1)[0] if "*" in p.name else label
    tags = []
    if "_filtered" in p.stem:
        tags.append("filtered by DLC")
    if p.stem.endswith(("_el", "_bx", "_sk")):
        tags.append("tracklets")
    return {"id": _id(p), "path": str(p), "rel": rel, "fmt": fmt, "format": FORMAT_NAMES.get(fmt, fmt),
            "video": str(video) if video else None, "label": label, "also": also, "tags": tags}


def _id(p: Path) -> str:
    import hashlib
    return hashlib.sha1(str(p).encode()).hexdigest()[:12]


def quick_info(entry: dict) -> dict:
    """Frames / bodyparts / individuals without reading all data (for the list)."""
    p = Path(entry["path"])
    try:
        if entry["fmt"] == "dlc" and p.suffix.lower() == ".csv":
            head = []
            with open(p, encoding="utf-8-sig", errors="replace") as f:
                for _ in range(4):
                    head.append(next(csv.reader([f.readline()])))
            k = next(i for i, r in enumerate(head) if _is_coords_row(r))
            rows = head[: k + 1]
            nidx = next(i for i, c in enumerate(rows[-1]) if c.strip().lower() in ("x", "y", "likelihood"))
            bps = list(dict.fromkeys(rows[-2][nidx:]))
            inds = list(dict.fromkeys(rows[1][nidx:])) if k == 3 else [""]
            return {"frames": max(0, count_lines(p) - k - 1), "bodyparts": len(bps), "individuals": len(inds)}
        if entry["fmt"] == "sleap-h5":
            import h5py
            with h5py.File(p, "r") as f:
                nn = len(f["node_names"]); sh = f["tracks"].shape
                nf = sh[3] if sh[1] == 2 else sh[0]
                nt = sh[0] if sh[1] == 2 else sh[3]
            return {"frames": int(nf), "bodyparts": nn, "individuals": int(nt)}
    except Exception:  # noqa: BLE001 - only for the list
        pass
    return {}


# ============================================================================ writing
def _fmt_col(v: np.ndarray, decimals: int) -> list[str]:
    out = np.char.mod(f"%.{decimals}f", v).astype(object)
    out[~np.isfinite(v)] = ""
    return out


def write_dlc_csv(path: Path, ds: Dataset, x, y, p, extra_points=None, decimals=4, scorer_suffix="", z=None):
    """DeepLabCut csv (3 header rows, 4 for multi-animal). extra_points: {name: (x, y[, z])} added as bodyparts
    of the first individual (e.g. a centroid you made). With z: DeepLabCut 3D layout (x, y, z, no likelihood)."""
    multi = ds.meta.get("multi") or len(ds.individuals) > 1
    scorer = (ds.scorer or "TrackKit") + scorer_suffix
    names_i, names_b, cols = [], [], []
    nb = len(ds.bodyparts)
    for t in range(x.shape[1]):
        ind, bp = ds.track_parts(t)
        if ds.meta.get("present") and not ds.meta["present"][t]:
            continue
        trip = (("x", x[:, t]), ("y", y[:, t]), ("z", z[:, t])) if z is not None else \
            (("x", x[:, t]), ("y", y[:, t]), ("likelihood", p[:, t]))
        for co, arr in trip:
            names_i.append(ind or "individual1"); names_b.append(bp); cols.append((co, arr))
    for name, pt in (extra_points or {}).items():
        ex, ey = pt[0], pt[1]
        trip = (("x", ex), ("y", ey), ("z", pt[2] if len(pt) > 2 and pt[2] is not None else np.full(len(ex), np.nan))) \
            if z is not None else (("x", ex), ("y", ey), ("likelihood", np.where(np.isfinite(ex), 1.0, np.nan)))
        for co, arr in trip:
            names_i.append(ds.individuals[0] or "individual1"); names_b.append(name); cols.append((co, arr))
    n = x.shape[0]
    header = [["scorer"] + [scorer] * len(cols)]
    if multi:
        header.append(["individuals"] + names_i)
    header.append(["bodyparts"] + names_b)
    header.append(["coords"] + [c for c, _ in cols])
    strcols = [_fmt_col(np.asarray(a, dtype=float), decimals) for _, a in cols]
    idx = ds.frames.astype(str) if len(ds.frames) == n else np.arange(n).astype(str)
    tmp = path.with_suffix(path.suffix + ".partial")
    with open(tmp, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerows(header)
        for i in range(n):
            w.writerow([idx[i]] + [c[i] for c in strcols])
    os.replace(tmp, path)
    _ = nb


def write_long_csv(path: Path, ds: Dataset, x, y, p, status, time=None, extra_points=None, decimals=4, z=None):
    """One row per frame and point: frame, time_s, individual, bodypart, x, y, [z,] likelihood, status."""
    from processing import status_words
    n, T = x.shape
    tmp = path.with_suffix(path.suffix + ".partial")
    nanc = np.full(n, np.nan)
    with open(tmp, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["frame", "time_s", "individual", "bodypart", "x", "y"] + (["z"] if z is not None else []) +
                   ["likelihood", "status"])
        pts = [(ds.track_parts(t), x[:, t], y[:, t], z[:, t] if z is not None else nanc, p[:, t], status[:, t]) for t in range(T)]
        for name, pt in (extra_points or {}).items():
            pz = pt[2] if len(pt) > 2 and pt[2] is not None else nanc
            pts.append(((ds.individuals[0], name), pt[0], pt[1], pz, nanc, np.zeros(n, np.uint8)))
        fx = [(_fmt_col(a, decimals), _fmt_col(b, decimals), _fmt_col(c, decimals), _fmt_col(d, 4)) for _, a, b, c, d, _ in pts]
        words = [[status_words(int(s)) for s in st] for *_, st in pts]
        tt = _fmt_col(time, 4) if time is not None else [""] * n
        for i in range(n):
            for k, ((ind, bp), *_r) in enumerate(pts):
                w.writerow([int(ds.frames[i]), tt[i], ind, bp, fx[k][0][i], fx[k][1][i]] +
                           ([fx[k][2][i]] if z is not None else []) + [fx[k][3][i], words[k][i]])
    os.replace(tmp, path)


def write_table_like(path: Path, ds: Dataset, x, y, p, z=None, decimals=4):
    """A copy of a table (generic .csv, Anipose) with the cleaned coordinates in the same columns;
    every other column is kept as it was. Removed points get empty cells."""
    lines = _read_lines(ds.path)
    delim = "\t" if lines and lines[0].count("\t") > lines[0].count(",") else ","
    rows = list(csv.reader(lines, delimiter=delim))
    parts = ds.meta.get("parts") or {}
    body = [r for r in rows[1:] if any(c.strip() for c in r)]
    if len(body) != ds.n:
        raise ReadError("The original table changed since it was opened – open it again.")
    for b, bp in enumerate(ds.bodyparts):
        cols = parts.get(bp, {})
        for k, arr in (("x", x), ("y", y), ("z", z), ("p", p)):
            if k not in cols or arr is None:
                continue
            vals = _fmt_col(np.asarray(arr[:, b], float), decimals if k != "p" else 4)
            j = cols[k]
            for i, r in enumerate(body):
                while len(r) <= j:
                    r.append("")
                r[j] = vals[i]
    tmp = path.with_suffix(path.suffix + ".partial")
    with open(tmp, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f, delimiter=delim)
        w.writerow(rows[0])
        w.writerows(body)
    os.replace(tmp, path)


def write_sleap_h5(path: Path, ds: Dataset, x, y, p):
    """A copy of the SLEAP analysis file with the cleaned coordinates."""
    import h5py
    tmp = path.with_suffix(".partial.h5")
    shutil.copyfile(ds.path, tmp)
    nn, nt = len(ds.bodyparts), len(ds.individuals)
    loc = np.full((ds.n, nn, 2, nt), np.nan)
    sc = np.full((ds.n, nn, nt), np.nan)
    for a in range(nt):
        loc[:, :, 0, a] = x[:, a * nn:(a + 1) * nn]
        loc[:, :, 1, a] = y[:, a * nn:(a + 1) * nn]
        sc[:, :, a] = p[:, a * nn:(a + 1) * nn]
    with h5py.File(tmp, "r+") as f:
        old = f["tracks"]
        dt = old.dtype
        data = np.transpose(loc, (3, 2, 1, 0)) if ds.meta.get("layout") == "tracks_first" else loc
        del f["tracks"]
        f.create_dataset("tracks", data=data.astype(dt), compression="gzip", compression_opts=1)
        if "point_scores" in f:
            dts = f["point_scores"].dtype
            sdata = np.transpose(sc, (2, 1, 0)) if ds.meta.get("layout") == "tracks_first" else sc
            del f["point_scores"]
            f.create_dataset("point_scores", data=sdata.astype(dts), compression="gzip", compression_opts=1)
        f.attrs["trackkit"] = json.dumps({"note": "coordinates cleaned with TrackKit"})
    os.replace(tmp, path)
