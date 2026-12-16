"""Reading single frames of the raw videos (exact frame numbers), as small JPEGs for the browser.

The tracking labels are drawn by the page on top of these frames, so the look can be changed freely
(the 'labeled videos' made by the trackers can't be changed). Reading the next frame is fast; jumping
far is a seek. Recently used frames are kept in memory.
"""
from __future__ import annotations

import threading
from collections import OrderedDict
from pathlib import Path

import cv2
import numpy as np

cv2.setNumThreads(2)


class Reader:
    def __init__(self, path: str):
        self.path = str(path)
        self.lock = threading.Lock()
        self.cap = cv2.VideoCapture(self.path)
        if not self.cap.isOpened():
            raise OSError(f"The video {Path(path).name} can't be opened.")
        self.n = int(self.cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        self.fps = float(self.cap.get(cv2.CAP_PROP_FPS) or 0) or None
        self.w = int(self.cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
        self.h = int(self.cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)
        self.pos = 0                      # index of the frame the next read() returns
        self.cache: OrderedDict = OrderedDict()

    def info(self) -> dict:
        return {"frames": self.n, "fps": self.fps, "width": self.w, "height": self.h, "path": self.path,
                "name": Path(self.path).name}

    def _read(self, i: int):
        if i != self.pos:
            if 0 < i - self.pos <= 30:                # a few frames ahead: reading is faster than seeking
                for _ in range(i - self.pos):
                    self.cap.grab()
            else:
                self.cap.set(cv2.CAP_PROP_POS_FRAMES, i)
            self.pos = i
        ok, img = self.cap.read()
        self.pos = i + 1 if ok else -1
        if not ok:
            self.cap.release()
            self.cap = cv2.VideoCapture(self.path)
            self.pos = 0
            return None
        return img

    def jpeg(self, i: int, max_w: int = 1280, quality: int = 82, gray=False, contrast=1.0, bright=0.0) -> bytes | None:
        key = (i, max_w, quality, gray, round(contrast, 2), round(bright, 1))
        with self.lock:
            hit = self.cache.get(key)
            if hit is not None:
                self.cache.move_to_end(key)
                return hit
            img = self._read(max(0, i))
        if img is None:
            return None
        if self.w > max_w > 0:
            s = max_w / self.w
            img = cv2.resize(img, (max_w, max(1, round(self.h * s))), interpolation=cv2.INTER_AREA)
        if gray:
            img = cv2.cvtColor(cv2.cvtColor(img, cv2.COLOR_BGR2GRAY), cv2.COLOR_GRAY2BGR)
        if contrast != 1.0 or bright:
            img = cv2.convertScaleAbs(img, alpha=contrast, beta=bright)
        ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, int(quality)])
        if not ok:
            return None
        data = buf.tobytes()
        with self.lock:
            self.cache[key] = data
            while len(self.cache) > 300:
                self.cache.popitem(last=False)
        return data

    def close(self):
        with self.lock:
            self.cap.release()


_READERS: OrderedDict = OrderedDict()
_RL = threading.Lock()


def reader(path: str) -> Reader:
    with _RL:
        r = _READERS.get(path)
        if r is None:
            r = Reader(path)
            _READERS[path] = r
            while len(_READERS) > 4:
                _, old = _READERS.popitem(last=False)
                old.close()
        else:
            _READERS.move_to_end(path)
        return r


def probe(path: str) -> dict:
    cap = cv2.VideoCapture(str(path))
    try:
        if not cap.isOpened():
            return {}
        return {"frames": int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0), "fps": float(cap.get(cv2.CAP_PROP_FPS) or 0) or None,
                "width": int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 0), "height": int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)}
    finally:
        cap.release()


def background(path: str, n: int = 25, max_w: int = 1280) -> bytes | None:
    """Median of frames spread over the video: the empty arena (handy to draw zones on)."""
    r = Reader(path)
    try:
        idx = np.linspace(0, max(0, r.n - 1), n).astype(int)
        imgs = [im for im in (r._read(int(i)) for i in idx) if im is not None]
        if not imgs:
            return None
        bg = np.median(np.stack(imgs), axis=0).astype(np.uint8)
        if r.w > max_w:
            bg = cv2.resize(bg, (max_w, round(r.h * max_w / r.w)), interpolation=cv2.INTER_AREA)
        return cv2.imencode(".jpg", bg, [cv2.IMWRITE_JPEG_QUALITY, 85])[1].tobytes()
    finally:
        r.close()
