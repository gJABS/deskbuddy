"""Laya can't reason over numbers (30% and 0% head drops scored the same), so posture goes into words."""

from __future__ import annotations

import itertools
import math
import statistics
from collections.abc import Sequence
from dataclasses import asdict, dataclass

# MediaPipe pose landmark indices.
NOSE, L_EAR, R_EAR, L_SHOULDER, R_SHOULDER, L_WRIST, R_WRIST = 0, 7, 8, 11, 12, 15, 16
HAND_POINTS = range(15, 23)  # wrists, pinkies, index fingers, and thumbs

MIN_VISIBILITY = 0.5
# shoulder widths from a phone's box that count as holding it
HAND_REACH = 0.4

# (x, y, visibility) in pixels
Point = tuple[float, float, float]


@dataclass
class Features:
    head_height: float  # (shoulder line - nose) / shoulder width; drops when slouching
    shoulder_width: float  # shoulder width / frame width; grows when leaning toward the camera
    shoulder_tilt: float  # degrees, positive when the left shoulder is lower
    head_pitch: float  # (nose - ear line) / ear distance; grows when looking down


@dataclass
class Deviation:
    head_drop: float  # fraction below the calibrated head height
    lean: float  # fraction closer than calibrated
    tilt: float  # degrees away from the calibrated shoulder angle
    look_down: float  # increase in head pitch


# medium sensitivity; low scales these by 1.4, high by 0.7
HEAD_LEVELS = (0.08, 0.15, 0.25)
LEAN_LEVELS = (0.10, 0.20)
TILT_LEVEL = 7.0
LOOK_DOWN_LEVEL = 0.25
SENSITIVITY_SCALE = {"low": 1.4, "medium": 1.0, "high": 0.7}

HEAD_TEXT = (
    "The person's head is at its normal upright height.",
    "The person's head has sunk slightly toward their shoulders.",
    "The person's head has sunk well down toward their shoulders.",
    "The person's head has sunk far down toward their shoulders, slumped low in the chair.",
)
LEAN_TEXT = (
    "They are sitting at their usual distance from the screen.",
    "They are leaning slightly toward the screen.",
    "They are leaning far forward toward the screen.",
)
TILT_TEXT = ("Their shoulders are level.", "Their shoulders are tilted to one side.")

PHONE_TEXT = {
    None: "No phone is visible.",
    "desk": "A phone is lying on the desk.",
    "hands": "A phone is visible in the person's hands.",
    "face": "A phone is held up near the person's face.",
}


def _visible(p: Point) -> bool:
    return p[2] >= MIN_VISIBILITY


def extract(points: Sequence[Point], frame_width: float) -> Features | None:
    """None if the head or shoulders are hidden."""
    nose, ls, rs = points[NOSE], points[L_SHOULDER], points[R_SHOULDER]
    if not (_visible(nose) and _visible(ls) and _visible(rs)):
        return None
    width = math.hypot(ls[0] - rs[0], ls[1] - rs[1])
    if width < 1:
        return None
    mid_y = (ls[1] + rs[1]) / 2
    # y grows downward; abs() handles mirrored frames
    tilt = math.degrees(math.atan2(ls[1] - rs[1], abs(ls[0] - rs[0])))

    le, re = points[L_EAR], points[R_EAR]
    if _visible(le) and _visible(re):
        ear_dist = max(math.hypot(le[0] - re[0], le[1] - re[1]), 1.0)
        pitch = (nose[1] - (le[1] + re[1]) / 2) / ear_dist
    else:
        pitch = 0.0

    return Features(
        head_height=(mid_y - nose[1]) / width,
        shoulder_width=width / frame_width,
        shoulder_tilt=tilt,
        head_pitch=pitch,
    )


def calibrate(samples: list[Features]) -> dict[str, float]:
    if not samples:
        raise ValueError("no samples")
    return {k: statistics.median(getattr(s, k) for s in samples) for k in asdict(samples[0])}


def smooth(samples: list[Features]) -> Features:
    return Features(**calibrate(samples))


def deviation(f: Features, cal: dict[str, float]) -> Deviation:
    return Deviation(
        head_drop=1 - f.head_height / cal["head_height"] if cal["head_height"] > 0 else 0.0,
        lean=f.shoulder_width / cal["shoulder_width"] - 1 if cal["shoulder_width"] > 0 else 0.0,
        tilt=abs(f.shoulder_tilt - cal["shoulder_tilt"]),
        look_down=f.head_pitch - cal["head_pitch"],
    )


def _level(value: float, thresholds: Sequence[float], scale: float) -> int:
    return sum(value >= t * scale for t in thresholds)


@dataclass
class Observation:
    head: int  # 0-3
    lean: int  # 0-2
    tilted: bool
    looking_down: bool

    def posture_text(self) -> str:
        return " ".join((HEAD_TEXT[self.head], LEAN_TEXT[self.lean], TILT_TEXT[int(self.tilted)]))

    def phone_text(self, phone: str | None) -> str:
        gaze = "looking down" if self.looking_down else "facing the screen"
        return f"Webcam observation: a person is at the desk {gaze}. {PHONE_TEXT[phone]}"

    def rule_posture(self) -> str:
        if self.head >= 2 or (self.head >= 1 and self.lean >= 1):
            return "slouching"
        if self.lean >= 2:
            return "leaning_in"
        if self.tilted:
            return "tilted"
        return "upright"


def posture_states() -> list[str]:
    levels = itertools.product(range(len(HEAD_TEXT)), range(len(LEAN_TEXT)), (False, True))
    return [Observation(head, lean, tilted, False).posture_text() for head, lean, tilted in levels]


def phone_states() -> list[str]:
    return [
        Observation(0, 0, False, looking_down).phone_text(phone)
        for looking_down, phone in itertools.product((False, True), PHONE_TEXT)
    ]


def observe(d: Deviation, sensitivity: str = "medium") -> Observation:
    scale = SENSITIVITY_SCALE.get(sensitivity, 1.0)
    return Observation(
        head=_level(d.head_drop, HEAD_LEVELS, scale),
        lean=_level(d.lean, LEAN_LEVELS, scale),
        tilted=d.tilt >= TILT_LEVEL * scale,
        looking_down=d.look_down >= LOOK_DOWN_LEVEL * scale,
    )


def phone_place(box: tuple[float, float, float, float], points: Sequence[Point]) -> str:
    """'face', 'hands', or 'desk'. `box` is (x, y, width, height) in pixels."""
    cx, cy = box[0] + box[2] / 2, box[1] + box[3] / 2
    ls, rs = points[L_SHOULDER], points[R_SHOULDER]
    width = max(abs(ls[0] - rs[0]), 1.0)
    left, right = min(ls[0], rs[0]) - width * 0.25, max(ls[0], rs[0]) + width * 0.25
    if cy < (ls[1] + rs[1]) / 2 and left <= cx <= right:
        return "face"
    # the holding hand looks barely visible, and fingers wrap the box's edges, not its center
    hands = [points[i] for i in HAND_POINTS]
    if min(_box_distance(box, p) for p in hands) <= width * HAND_REACH:
        return "hands"
    # webcams rarely see the desk: below the shoulders usually means held
    return "desk" if any(_visible(p) for p in hands) else "hands"


def _box_distance(box: tuple[float, float, float, float], p: Point) -> float:
    x, y, w, h = box
    return math.hypot(max(x - p[0], 0.0, p[0] - x - w), max(y - p[1], 0.0, p[1] - y - h))
