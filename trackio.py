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

FORMAT_NAMES = {"dlc": "DeepLabCut", "dlc-ma": "DeepLabCut (multi-animal)", "sleap-h5": "SLEAP analysis .h5",
                "sleap-csv": "SLEAP .csv", "yolo": "YOLO pose labels", "generic": "Table (.csv)"}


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
    notes: list = field(default_factory=list)          # remarks for the user (e.g. "z ignored")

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
    present = np.zeros(ni * nb, bool)
    notes = []
    for a, ind in enumerate(inds):
        for b, bp in enumerate(bps):
            t = a * nb + b
            if (ind, bp, "x") in where:
                x[:, t] = values[:, where[(ind, bp, "x")]]
                y[:, t] = values[:, where[(ind, bp, "y")]]
                present[t] = True
                if (ind, bp, "likelihood") in where:
                    p[:, t] = values[:, where[(ind, bp, "likelihood")]]
    if any(co == "z" for (_, _, co) in where):
        notes.append("3D file: only x and y are used (z is ignored).")
    frames = _frames_from_index(index, n)
    ds = Dataset(path=Path(path), fmt="dlc-ma" if multi and ni > 1 else "dlc", individuals=inds if multi else [""],
                 bodyparts=bps, x=x, y=y, p=p, frames=frames, scorer=scorer, notes=notes)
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
        ds.skeleton = [["left_ear", "left_eye"], ["right_ear", "right_eye"], ["left_eye", "nose"], ["right_eye", "nose"],
                       ["left_shoulder", "right_shoulder"], ["left_shoulder", "left_elbow"], ["left_elbow", "left_wrist"],
                       ["right_shoulder", "right_elbow"], ["right_elbow", "right_wrist"], ["left_shoulder", "left_hip"],
                       ["right_shoulder", "right_hip"], ["left_hip", "right_hip"], ["left_hip", "left_knee"],
                       ["left_knee", "left_ankle"], ["right_hip", "right_knee"], ["right_knee", "right_ankle"]]
    return ds


# ============================================================================ generic table
_XY = re.compile(r"^(.*?)[\s_.:-]*(x|y)$", re.I)
_P = re.compile(r"^(.*?)[\s_.:-]*(likelihood|score|conf|confidence|prob|probability|p)$", re.I)
_FRAME = {"frame", "frames", "frame_idx", "frame_index", "frameindex", "index", "frame_number", "frame_no", ""}


def generic_columns(hdr: list[str]):
    low = [h.strip() for h in hdr]
    parts = {}
    for j, h in enumerate(low):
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
    x = np.column_stack([col[parts[b]["x"]] for b in bps]) if n else np.zeros((0, len(bps)))
    y = np.column_stack([col[parts[b]["y"]] for b in bps]) if n else np.zeros((0, len(bps)))
    p = np.column_stack([col[parts[b]["p"]] if "p" in parts[b] else np.full(n, np.nan) for b in bps]) if n else np.zeros((0, len(bps)))
    frames = _frames_from_index(col[fcol], n) if fcol is not None and n else np.arange(n)
    ds = Dataset(path=Path(path), fmt="generic", individuals=[""], bodyparts=bps, x=x, y=y, p=p, frames=frames)
    ds.meta.update(columns=hdr)
    return ds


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
            parts, _ = generic_columns(next(csv.reader([head[0].replace("\t", ",")])) if head[0] else [])
            if parts:
                return "generic"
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
        except Exception:  # noqa: BLE001 - not an h5 we know
            return None
    return None


def read(path, fmt=None, video_size=None) -> Dataset:
    path = Path(path)
    if fmt == "yolo" or (fmt is None and "*" in path.name):
        stem = path.name.rsplit("_*", 1)[0]
        return read_yolo(path.parent, stem, video_size)
    fmt = fmt or sniff(path)
    if fmt in ("dlc", "dlc-ma"):
        ds = read_dlc_h5(path) if path.suffix.lower() in (".h5", ".hdf5") else read_dlc_csv(path)
    elif fmt == "sleap-h5":
        ds = read_sleap_h5(path)
    elif fmt == "sleap-csv":
        ds = read_sleap_csv(path)
    elif fmt == "generic":
        ds = read_generic(path)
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
    videos, cands, skipped, yolo_dirs = [], [], [], set()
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
        elif ext in (".csv", ".tsv", ".h5", ".hdf5"):
            if p.name.endswith(("_meta.pickle", "_full.pickle")):
                continue
            fmt = sniff(p)
            if fmt:
                cands.append((p, fmt))
    # the same data saved twice (DeepLabCut writes .h5 and, optionally, .csv): keep one, the .csv
    by_stem = {}
    for p, fmt in cands:
        by_stem.setdefault((p.parent, p.stem), []).append((p, fmt))
    out = []
    for (parent, stem), lst in by_stem.items():
        lst.sort(key=lambda t: 0 if t[0].suffix.lower() == ".csv" else 1)
        p, fmt = lst[0]
        v = match_video(stem, videos, parent)
        out.append(_entry(folder, p, fmt, v, [str(q) for q, _ in lst[1:]]))
    for d in sorted(yolo_dirs):
        for stem in yolo_groups(d):
            v = match_video(stem, videos, d.parent)
            out.append(_entry(folder, d / f"{stem}_*.txt", "yolo", v, []))
    # filtered and unfiltered predictions of one video: both listed, the filtered one marked
    out.sort(key=lambda d: (d["video"] or "~", d["rel"].lower()))
    used = {d["video"] for d in out if d["video"]}
    lonely = [str(v) for v in videos if str(v) not in used]
    return {"datasets": out, "videos": [str(v) for v in videos], "videos_without_data": lonely, "skipped": skipped}


def _entry(root: Path, p: Path, fmt: str, video: Path | None, also: list) -> dict:
    try:
        rel = str(p.relative_to(root))
    except ValueError:
        rel = p.name
    label = video.stem if video else re.split(r"DLC_|\.predictions|\.analysis", p.stem)[0]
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


def write_dlc_csv(path: Path, ds: Dataset, x, y, p, extra_points=None, decimals=4, scorer_suffix=""):
    """DeepLabCut csv (3 header rows, 4 for multi-animal). extra_points: {name: (x, y)} added as bodyparts
    of the first individual (e.g. a centroid you made)."""
    multi = ds.meta.get("multi") or len(ds.individuals) > 1
    scorer = (ds.scorer or "TrackKit") + scorer_suffix
    names_i, names_b, cols = [], [], []
    nb = len(ds.bodyparts)
    for t in range(x.shape[1]):
        ind, bp = ds.track_parts(t)
        if ds.meta.get("present") and not ds.meta["present"][t]:
            continue
        for co, arr in (("x", x[:, t]), ("y", y[:, t]), ("likelihood", p[:, t])):
            names_i.append(ind or "individual1"); names_b.append(bp); cols.append((co, arr))
    for name, (ex, ey) in (extra_points or {}).items():
        for co, arr in (("x", ex), ("y", ey), ("likelihood", np.where(np.isfinite(ex), 1.0, np.nan))):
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


def write_long_csv(path: Path, ds: Dataset, x, y, p, status, time=None, extra_points=None, decimals=4):
    """One row per frame and point: frame, time_s, individual, bodypart, x, y, likelihood, status."""
    from processing import status_words
    n, T = x.shape
    tmp = path.with_suffix(path.suffix + ".partial")
    with open(tmp, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["frame", "time_s", "individual", "bodypart", "x", "y", "likelihood", "status"])
        pts = [(ds.track_parts(t), x[:, t], y[:, t], p[:, t], status[:, t]) for t in range(T)]
        for name, (ex, ey) in (extra_points or {}).items():
            pts.append(((ds.individuals[0], name), ex, ey, np.full(n, np.nan), np.zeros(n, np.uint8)))
        fx = [(_fmt_col(a, decimals), _fmt_col(b, decimals), _fmt_col(c, 4)) for _, a, b, c, _ in pts]
        words = [[status_words(int(s)) for s in st] for *_, st in pts]
        tt = _fmt_col(time, 4) if time is not None else [""] * n
        for i in range(n):
            for k, ((ind, bp), *_r) in enumerate(pts):
                w.writerow([int(ds.frames[i]), tt[i], ind, bp, fx[k][0][i], fx[k][1][i], fx[k][2][i], words[k][i]])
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
