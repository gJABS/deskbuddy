"""Study logs: append-only JSONL per invited participant, never video or landmarks."""

from __future__ import annotations

import copy
import hashlib
import hmac
import json
import math
import re
import threading
import time
from collections.abc import Callable
from dataclasses import asdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from . import config
from .config import Settings
from .monitor import Tick

# IDs become folder names
NAME = re.compile(r"[A-Za-z0-9_-]{1,32}")
INVITE_CHARS = 12  # 48 bits of HMAC, unguessable over HTTP
NOTICE_VERSION = 1  # bump when the consent card's wording changes
SCHEDULE_CHECK_S = 5.0  # schedule edits apply within this long
MAX_UTC_OFFSET_MIN = 14 * 60  # the widest real time-zone offset

PROTOCOL_FILE = "protocol.json"
PROTOCOL_HISTORY_FILE = "protocol_history.jsonl"
PARTICIPANT_FILE = "participant.json"
LOG_FILE = "log.jsonl"

FEEDBACK_ANSWERS = ("right", "wrong")  # "Was this right?"

SWITCHES = ("reminders", "cover_page", "ask_feedback", "lock_settings")
ANALYSIS = ("reference_episode_s", "response_window_s")
OPTIONS = ("recalibrate_daily", "ask_feedback_outside_blocks")


def _template_condition(reminders: bool, slouch_s: float, phone_s: float, cooldown_s: float) -> dict:
    # only timing varies between template conditions
    return {
        "reminders": reminders, "cover_page": True, "ask_feedback": reminders, "lock_settings": True,
        "settings": {"slouch_delay_s": slouch_s, "phone_delay_s": phone_s, "alert_cooldown_s": cooldown_s,
                     "grace_s": 3.0, "sensitivity": "medium", "detect_phone": True,
                     "notify_desktop": True, "notify_sound": True},
    }


# a starter only: researchers replace it before the pilot
DEFAULT_PROTOCOL = {
    "conditions": {
        "off": _template_condition(False, 20.0, 30.0, 120.0),  # reminders logged, not sent
        "sparse": _template_condition(True, 60.0, 90.0, 300.0),
        "moderate": _template_condition(True, 20.0, 30.0, 120.0),
        "frequent": _template_condition(True, 10.0, 15.0, 30.0),
    },
    "analysis": {"reference_episode_s": 20.0, "response_window_s": 30.0},
    "recalibrate_daily": True,
    "ask_feedback_outside_blocks": True,
}

# one lock for every study file write in this process
_lock = threading.RLock()


class Conflict(RuntimeError):
    """E.g. changing settings during a locked block."""


class NotEnrolled(LookupError):
    """This browser isn't in the study, or the participant doesn't exist."""


def check_name(value, what: str = "participant ID") -> str:
    if not isinstance(value, str) or not NAME.fullmatch(value):
        raise ValueError(f"{what} must be 1-32 letters, digits, '-' or '_'")
    return value


def invite_code(key: str, pid: str) -> str:
    digest = hmac.new(key.encode(), check_name(pid).encode(), hashlib.sha256).hexdigest()
    return f"{pid}.{digest[:INVITE_CHARS]}"


def check_invite(key: str, invite) -> str | None:
    if not isinstance(invite, str):
        return None
    pid = invite.rpartition(".")[0]
    if not NAME.fullmatch(pid):
        return None
    return pid if hmac.compare_digest(invite_code(key, pid), invite) else None


def check_utc_offset(value) -> int:
    """Minutes east of UTC."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or abs(value) > MAX_UTC_OFFSET_MIN:
        raise ValueError("utc_offset_min must be a number of minutes within 14 hours of UTC")
    return int(value)


def local_day(t: float, utc_offset_min: int) -> str:
    return (datetime.fromtimestamp(t, timezone.utc) + timedelta(minutes=utc_offset_min)).date().isoformat()


def condition_order(conditions: list[str], k: int) -> list[str]:
    """Row k of a balanced Latin square (Williams design); odd counts need twice the rows."""
    n = len(conditions)
    first, low, high = [0], 1, n - 1
    while len(first) < n:
        first.append(low if len(first) % 2 else high)
        if len(first) % 2:
            high -= 1
        else:
            low += 1
    rows = [[(c + i) % n for c in first] for i in range(n)]
    if n % 2:
        rows += [row[::-1] for row in rows]
    return [conditions[j] for j in rows[k % len(rows)]] if n else []


def validate_protocol(data) -> dict:
    """Raises ValueError naming the bad field."""
    if not isinstance(data, dict):
        raise ValueError("the protocol must be a JSON object")
    unknown = set(data) - {"conditions", "analysis", *OPTIONS}
    if unknown:
        raise ValueError(f"unknown protocol field {sorted(unknown)[0]!r}")
    conditions = data.get("conditions")
    if not isinstance(conditions, dict) or not conditions:
        raise ValueError("the protocol needs at least one condition")
    clean: dict = {"conditions": {}, "analysis": {}}
    for name, cond in conditions.items():
        clean["conditions"][check_name(name, "a condition name")] = _clean_condition(name, cond)

    analysis = data.get("analysis", {})
    if not isinstance(analysis, dict):
        raise ValueError("analysis must be an object")
    for key in analysis:
        if key not in ANALYSIS:
            raise ValueError(f"unknown analysis parameter {key!r}")
    for key in ANALYSIS:
        value = analysis.get(key, DEFAULT_PROTOCOL["analysis"][key])
        number = isinstance(value, (int, float)) and not isinstance(value, bool)
        if not (number and math.isfinite(value) and value > 0):
            raise ValueError(f"{key} must be a positive number of seconds")
        clean["analysis"][key] = float(value)

    for key in OPTIONS:
        value = data.get(key, DEFAULT_PROTOCOL[key])
        if not isinstance(value, bool):
            raise ValueError(f"{key} must be true or false")
        clean[key] = value
    return clean


def _clean_condition(name: str, cond) -> dict:
    if not isinstance(cond, dict):
        raise ValueError(f"condition {name!r} must be an object")
    unknown = set(cond) - {*SWITCHES, "settings"}
    if unknown:
        raise ValueError(f"condition {name!r}: unknown field {sorted(unknown)[0]!r}")
    clean = {}
    for switch in SWITCHES:
        value = cond.get(switch, True)
        if not isinstance(value, bool):
            raise ValueError(f"condition {name!r}: {switch} must be true or false")
        clean[switch] = value
    settings = cond.get("settings", {})
    if not isinstance(settings, dict):
        raise ValueError(f"condition {name!r}: settings must be an object")
    # same validation as the Settings panel
    trial = Settings()
    try:
        trial.update(settings)
    except (TypeError, ValueError) as e:
        raise ValueError(f"condition {name!r}: {e}") from None
    clean["settings"] = {key: getattr(trial, key) for key in settings}
    return clean


def load_protocol(root: Path) -> dict:
    saved = config.read_json(root, PROTOCOL_FILE)
    return validate_protocol(saved) if saved is not None else copy.deepcopy(DEFAULT_PROTOCOL)


def protocol_saved(root: Path) -> bool:
    return (root / PROTOCOL_FILE).is_file()


def save_protocol(root: Path, data, clock: Callable[[], float] = time.time) -> dict:
    protocol = validate_protocol(data)
    with _lock:
        for record in list_participants(root):
            if record.get("withdrawn"):
                continue
            used = set(record.get("order", [])) | set(record.get("schedule", {}).values())
            missing = used - set(protocol["conditions"])
            if missing:
                raise ValueError(f"{record['id']}'s plan still uses condition {sorted(missing)[0]!r}")
        config.write_json(root, PROTOCOL_FILE, protocol)
        _append(root / PROTOCOL_HISTORY_FILE, {"t": round(clock(), 3), "protocol": protocol})
    return protocol


def load_participant(root: Path, pid) -> dict | None:
    if not isinstance(pid, str) or not NAME.fullmatch(pid):
        return None
    return config.read_json(root / pid, PARTICIPANT_FILE)


def list_participants(root: Path) -> list[dict]:
    if not root.is_dir():
        return []
    records = (config.read_json(folder, PARTICIPANT_FILE) for folder in sorted(root.iterdir()) if folder.is_dir())
    return [r for r in records if r]


def suggest_id(root: Path) -> str:
    taken = {r["id"].upper() for r in list_participants(root)}
    n = len(taken) + 1
    while f"P{n:02d}" in taken:
        n += 1
    return f"P{n:02d}"


def create_participant(root: Path, pid, clock: Callable[[], float] = time.time) -> dict:
    check_name(pid)
    conditions = list(load_protocol(root)["conditions"])
    with _lock:
        if (root / pid).exists():
            raise Conflict(f"{pid} already exists.")
        # withdrawn participants still count, so orders don't shift
        k = len(list_participants(root))
        record = {"id": pid, "created": round(clock(), 3), "order": condition_order(conditions, k),
                  "schedule": {}, "schedule_stopped": None, "done": [], "blocks": 0, "joined": None,
                  "withdrawn": None, "utc_offset_min": None}
        config.write_json(root / pid, PARTICIPANT_FILE, record)
    return record


def update_plan(root: Path, pid: str, order=None, schedule=None) -> dict:
    """schedule: {"YYYY-MM-DD": condition}"""
    names = set(load_protocol(root)["conditions"])
    if order is not None:
        if not isinstance(order, list) or not all(isinstance(c, str) for c in order):
            raise ValueError("order must be a list of condition names")
        for c in order:
            if c not in names:
                raise ValueError(f"order: unknown condition {c!r}")
    clean_schedule = None
    if schedule is not None:
        if not isinstance(schedule, dict):
            raise ValueError("schedule must map dates to conditions")
        clean_schedule = {}
        for day, cond in schedule.items():
            try:
                day = date.fromisoformat(day).isoformat()
            except (TypeError, ValueError):
                raise ValueError(f"schedule date {day!r} must look like 2026-11-30") from None
            if cond not in names:
                raise ValueError(f"schedule {day}: unknown condition {cond!r}")
            clean_schedule[day] = cond

    def change(record: dict) -> None:
        if order is not None:
            record["order"] = order
        if clean_schedule is not None:
            record["schedule"] = dict(sorted(clean_schedule.items()))

    return _change_participant(root, pid, change)


def withdraw(root: Path, pid: str, clock: Callable[[], float] = time.time) -> None:
    """Keeps a tombstone so the ID and invite are never reused."""
    with _lock:
        _change_participant(root, pid, lambda r: r.update(withdrawn=round(clock(), 3)))
        (root / pid / LOG_FILE).unlink(missing_ok=True)


def log_path(root: Path, pid: str) -> Path:
    return root / check_name(pid) / LOG_FILE


def _change_participant(root: Path, pid: str, change: Callable[[dict], None]) -> dict:
    with _lock:
        record = load_participant(root, pid)
        if record is None:
            raise NotEnrolled(f"There's no participant {pid}.")
        change(record)
        config.write_json(root / pid, PARTICIPANT_FILE, record)
        return record


def _append(path: Path, record: dict) -> None:
    with _lock, path.open("a") as f:
        f.write(json.dumps(record, separators=(",", ":")) + "\n")


def _append_log(path: Path, record: dict) -> bool:
    """False if they withdrew; a deleted log is never recreated."""
    with _lock:
        if not path.is_file():
            return False
        _append(path, record)
        return True


def tick_record(tick: Tick, phone_place: str | None, posture_ep: float | None, phone_ep: float | None,
                rate: float) -> dict:
    """Judged ticks log both Laya's and the rule's answers, for comparing them later."""
    rec = {"type": "tick", "status": tick.status, "posture_ep": _round(posture_ep, 1),
           "phone_ep": _round(phone_ep, 1), "rate": round(rate, 1)}
    j, d, o = tick.judgment, tick.deviation, tick.observation
    if j is not None and d is not None and o is not None:
        rec.update(posture=j.posture, rule=o.rule_posture(), source=j.source)
        rec.update({f"p_{label}": round(p, 4) for label, p in j.posture_probs.items()})
        rec.update(phone=j.phone, phone_p=_round(j.phone_prob, 4), phone_place=phone_place,
                   head=o.head, lean=o.lean, tilted=o.tilted, looking_down=o.looking_down,
                   head_drop=round(d.head_drop, 4), lean_frac=round(d.lean, 4), tilt=round(d.tilt, 2),
                   look_down=round(d.look_down, 4))
    return rec


def _round(value: float | None, digits: int) -> float | None:
    return None if value is None else round(value, digits)


class Study:
    """Called under the owner's lock. The log carries only a hash of the session ID."""

    def __init__(self, root: Path, home: Path, clock: Callable[[], float] = time.time):
        self.root = root
        self.home = home
        self._clock = clock
        self.session = hashlib.sha256(home.name.encode()).hexdigest()[:8]
        saved = config.load_enrollment(home)
        self._visits: dict[str, int] = saved.get("visits", {})
        self.participant: str | None = saved.get("participant")
        self.block: dict | None = saved.get("block")
        self.utc_offset_min: int = saved.get("utc_offset_min", 0)
        if self.participant is not None and not self._active(self.participant):
            self.participant, self.block = None, None
        self._protocol = self._load_protocol()
        self._next_schedule_check = 0.0
        self._last_status: str | None = None

    @property
    def enrolled(self) -> bool:
        return self.participant is not None

    @property
    def visit(self) -> int:
        return self._visits.get(self.participant, 0) if self.participant else 0

    @property
    def delivers(self) -> bool:
        return self.block is None or self.block["reminders"]

    @property
    def locked(self) -> bool:
        return self.block is not None and self.block["lock_settings"]

    @property
    def asks_feedback(self) -> bool:
        return self.block["ask_feedback"] if self.block else self._protocol["ask_feedback_outside_blocks"]

    def status(self, calibrated_at: float | None) -> dict | None:
        if self.participant is None:
            return None
        b, now = self.block, self._clock()
        stale = (self._protocol["recalibrate_daily"] and calibrated_at is not None
                 and local_day(calibrated_at, self.utc_offset_min) < local_day(now, self.utc_offset_min))
        return {
            "participant": self.participant,
            "visit": self.visit,
            "ask_feedback": self.asks_feedback,
            "recalibrate": stale,
            "block": None if b is None else {
                "number": b["number"], "started": b["started"], "cover_page": b["cover_page"],
                "lock_settings": b["lock_settings"],
            },
        }

    def live(self) -> dict:
        """For the research page only: it may name the condition."""
        b = self.block
        return {"visit": self.visit, "block": None if b is None else {
            "number": b["number"], "condition": b["condition"], "scheduled": b["scheduled"] is not None,
            "started": b["started"]}}

    def join(self, pid: str, utc_offset_min: int, settings: Settings, calibration: dict | None) -> None:
        if self.participant not in (None, pid):
            self.leave(settings)  # a shared lab laptop moving on to the next participant
        with _lock:
            if not self._active(pid, creating=True):
                raise NotEnrolled("This invite is no longer valid.")
            log_path(self.root, pid).touch()
            first = load_participant(self.root, pid)["joined"] is None
            _change_participant(self.root, pid, lambda r: r.update(
                joined=r["joined"] or round(self._clock(), 3), utc_offset_min=utc_offset_min))
        self.participant, self.utc_offset_min = pid, utc_offset_min
        self._protocol = self._load_protocol()
        self._next_schedule_check = 0.0
        self._save()
        self.record("join", first=first, notice_version=NOTICE_VERSION, utc_offset_min=utc_offset_min,
                    settings=asdict(settings), calibration=calibration)

    def start_visit(self, utc_offset_min: int, calibrated_at: float | None) -> None:
        pid = self._require()
        self._visits[pid] = self.visit + 1
        self.utc_offset_min = utc_offset_min
        self._protocol = self._load_protocol()
        self._save()
        _change_participant(self.root, pid, lambda r: r.update(utc_offset_min=utc_offset_min))
        age = None if calibrated_at is None else round((self._clock() - calibrated_at) / 3600, 2)
        self.record("visit_start", utc_offset_min=utc_offset_min, calibration_age_h=age)

    def leave(self, settings: Settings, delete: bool = False) -> None:
        pid = self._require()
        self.end_block(settings, "left")
        self.record("leave", deleted=delete)
        self.participant = None
        self._save()
        if delete:
            withdraw(self.root, pid, self._clock)

    def record(self, type: str, **fields) -> None:
        if self.participant is not None:
            self.write(self._stamp({"type": type, **fields}))

    def tick(self, tick: Tick, connected: bool, phone_place: str | None, posture_ep: float | None,
             phone_ep: float | None, rate: float) -> dict | None:
        """Without a camera feed only changes are written."""
        if self.participant is None or (not connected and tick.status == self._last_status):
            return None
        self._last_status = tick.status
        return self._stamp(tick_record(tick, phone_place, posture_ep, phone_ep, rate))

    def write(self, record: dict) -> None:
        if self.participant is not None and not _append_log(log_path(self.root, self.participant), record):
            self.participant, self.block = None, None  # withdrawn elsewhere

    def _stamp(self, record: dict) -> dict:
        b = self.block
        return {"t": round(self._clock(), 3), "type": record.pop("type"), "session": self.session,
                "visit": self.visit, "block": b["number"] if b else None,
                "condition": b["condition"] if b else None, **record}

    def start_block(self, name: str, settings: Settings, manual: bool = True, day: str | None = None) -> None:
        """A researcher's block replaces a scheduled one, not another researcher's."""
        pid = self._require()
        cond = load_protocol(self.root)["conditions"].get(name)
        if cond is None:
            raise ValueError(f"unknown condition {name!r}")
        if self.block is not None:
            if not self.block["scheduled"]:
                raise Conflict(f"Block {self.block['number']} is still running. End it first.")
            self.end_block(settings, "replaced")
        restore = asdict(settings)
        settings.update(cond["settings"])
        record = _change_participant(self.root, pid, lambda r: r.update(blocks=r.get("blocks", 0) + 1))
        self.block = {"number": record["blocks"], "condition": name, "scheduled": None if manual else day,
                      "started": round(self._clock(), 3), "restore": restore,
                      **{s: cond[s] for s in SWITCHES}}
        self._save()
        self.record("block_start", manual=manual, day=day, repeat=manual and name in record.get("done", []),
                    switches={s: cond[s] for s in SWITCHES}, settings=asdict(settings))

    def end_block(self, settings: Settings, reason: str) -> None:
        """reason "ended" (a researcher) also stops the field schedule for the rest of the day."""
        b = self.block
        if b is None:
            return
        self.record("block_end", reason=reason)
        settings.update(b["restore"])
        self.block = None
        self._save()
        if reason == "ended":
            today = local_day(self._clock(), self.utc_offset_min)

            def change(record: dict) -> None:
                record["schedule_stopped"] = today
                if b["scheduled"] is None:
                    record["done"].append(b["condition"])

            _change_participant(self.root, self._require(), change)

    def schedule_change(self) -> tuple[str | None, str] | None:
        """(condition or None, local day) when the schedule wants a different block, else None."""
        now = self._clock()
        if self.participant is None or now < self._next_schedule_check:
            return None
        self._next_schedule_check = now + SCHEDULE_CHECK_S
        record = load_participant(self.root, self.participant) or {}
        self._protocol = self._load_protocol()
        if self.block is not None and self.block["scheduled"] is None:
            return None
        day = local_day(now, self.utc_offset_min)
        wanted = None if record.get("schedule_stopped") == day else record.get("schedule", {}).get(day)
        if wanted not in self._protocol["conditions"]:
            wanted = None
        running = (self.block["condition"], self.block["scheduled"]) if self.block else (None, None)
        if running == (wanted, day) or (wanted is None and self.block is None):
            return None
        return wanted, day

    def _require(self) -> str:
        if self.participant is None:
            raise NotEnrolled("This browser isn't in the study.")
        return self.participant

    def _active(self, pid: str, creating: bool = False) -> bool:
        record = load_participant(self.root, pid)
        return bool(record) and not record.get("withdrawn") and (creating or log_path(self.root, pid).is_file())

    def _load_protocol(self) -> dict:
        # a bad hand-edited protocol mustn't stop judging
        try:
            return load_protocol(self.root)
        except ValueError:
            return getattr(self, "_protocol", None) or copy.deepcopy(DEFAULT_PROTOCOL)

    def _save(self) -> None:
        config.save_enrollment({"participant": self.participant, "visits": self._visits, "block": self.block,
                                "utc_offset_min": self.utc_offset_min}, self.home)
