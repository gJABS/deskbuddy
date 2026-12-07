from __future__ import annotations

import math
import threading
import time
from collections import deque
from collections.abc import Sequence
from dataclasses import dataclass

from .posture import Features, Point, extract, phone_place

NUM_LANDMARKS = 33
MAX_RATE = 30  # readings per second the buffer is sized for
STALE_S = 3.0  # silence this long: camera tab closed or camera off


@dataclass
class Sample:
    t: float
    present: bool
    features: Features | None
    phone: str | None


def _number(v) -> float:
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
        raise ValueError("landmark values must be finite numbers")
    return float(v)


def parse_points(raw) -> list[Point] | None:
    """33 [x, y, visibility] in pixels, or None when nobody is in frame."""
    if raw is None:
        return None
    if not isinstance(raw, list) or len(raw) != NUM_LANDMARKS:
        raise ValueError(f"points must be a list of {NUM_LANDMARKS} landmarks")
    points = []
    for p in raw:
        if not isinstance(p, (list, tuple)) or len(p) != 3:
            raise ValueError("each landmark must be [x, y, visibility]")
        points.append((_number(p[0]), _number(p[1]), _number(p[2])))
    return points


def parse_box(raw) -> tuple | None:
    if raw is None:
        return None
    if not isinstance(raw, (list, tuple)) or len(raw) != 4:
        raise ValueError("phone must be [x, y, width, height]")
    return tuple(_number(v) for v in raw)


class Feed:
    def __init__(self, clock=time.monotonic):
        self._clock = clock
        self._lock = threading.Lock()
        self._samples: deque[Sample] = deque(maxlen=MAX_RATE * 10)

    def add(self, points: Sequence[Point] | None, frame_width: float, phone_box=None) -> Sample:
        if not (isinstance(frame_width, (int, float)) and frame_width > 0):
            raise ValueError("width must be a positive number")
        features = extract(points, frame_width) if points else None
        phone = phone_place(phone_box, points) if phone_box is not None and points else None
        sample = Sample(self._clock(), points is not None, features, phone)
        with self._lock:
            self._samples.append(sample)
        return sample

    def recent(self, seconds: float) -> list[Sample]:
        cutoff = self._clock() - seconds
        with self._lock:
            return [s for s in self._samples if s.t >= cutoff]

    def connected(self) -> bool:
        with self._lock:
            return bool(self._samples) and self._clock() - self._samples[-1].t <= STALE_S

    def rate(self) -> float:
        """Over the last two seconds."""
        return len(self.recent(2.0)) / 2.0
