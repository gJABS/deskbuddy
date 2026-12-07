"""One user's Desk Buddy. Methods are safe to call from the web server's threads."""

from __future__ import annotations

import threading
import time
from collections import Counter, deque
from dataclasses import asdict
from pathlib import Path

from .config import Settings, load_calibration, load_settings, save_calibration, save_settings, study_dir
from .feed import Feed, Sample
from .judge import Judgment, Laya
from .monitor import JUDGE_INTERVAL_S, Monitor
from .posture import Features, Observation, calibrate, smooth
from .study import FEEDBACK_ANSWERS, Conflict, Study

CALIBRATION_S = 3.0
SETTLE_S = 1.0  # time to sit up before calibration samples start
MIN_CALIBRATION_SAMPLES = 10
WINDOW_S = 1.0  # readings are smoothed over this window before judging


def summarize(samples: list[Sample]):
    """Smooth one window of readings into (present, features, phone)."""
    if not samples:
        return False, None, None
    present = sum(s.present for s in samples) >= len(samples) / 2
    valid: list[Features] = [s.features for s in samples if s.features is not None]
    features = smooth(valid) if len(valid) >= len(samples) / 2 else None
    phones = Counter(s.phone for s in samples if s.phone)
    phone = phones.most_common(1)[0][0] if phones and sum(phones.values()) >= len(samples) / 4 else None
    return present, features, phone


class DeskBuddy:
    def __init__(self, laya: Laya, home: Path, settings: Settings | None = None):
        self.laya = laya
        self.home = home
        self.settings = settings or load_settings(home)
        self.lock = threading.RLock()
        self.feed = Feed()
        self.monitor = Monitor(self.settings, judge=self._judge, alert=self._alert)
        self.monitor.set_calibration(load_calibration(home))
        self.alerts: deque[dict] = deque(maxlen=20)
        self._alert_id = 0
        self.calibration = {"active": False, "phase": None, "progress": 0.0, "error": None}
        self.study = Study(study_dir(), home)
        self._running = threading.Event()

    def start(self) -> None:
        self._running.set()
        threading.Thread(target=self._loop, daemon=True, name="monitor").start()

    def stop(self) -> None:
        self._running.clear()

    def _loop(self) -> None:
        while self._running.is_set():
            time.sleep(JUDGE_INTERVAL_S)
            self.tick()

    def tick(self) -> None:
        """Called every JUDGE_INTERVAL_S by the monitor thread."""
        if self.calibration["active"]:
            return
        connected = self.feed.connected()
        present, features, phone = summarize(self.feed.recent(WINDOW_S)) if connected else (False, None, None)
        now = time.monotonic()
        with self.lock:
            if connected:
                self._follow_schedule()
                tick = self.monitor.tick(present, features, phone, now)
            else:
                tick = self.monitor.no_feed()
            m = self.monitor
            record = self.study.tick(tick, connected, phone, m.posture.running(now), m.phone.running(now),
                                     self.feed.rate())
        # outside the lock, so page requests aren't held up
        if record is not None:
            self.study.write(record)

    def _judge(self, obs: Observation, phone: str | None, check_phone: bool) -> Judgment:
        return self.laya.judge(obs, phone, check_phone)

    def _alert(self, kind: str, message: str) -> None:
        """In a reminders-off block a reminder is only logged, never delivered."""
        delivered = self.study.delivers
        alert_id = self._queue(kind, message) if delivered else self._next_alert_id()
        episode = self.monitor.posture if kind == "posture" else self.monitor.phone
        self.study.record("reminder", id=alert_id, kind=kind, message=message, delivered=delivered,
                          asked=delivered and self.study.asks_feedback,
                          episode_s=round(episode.elapsed(time.monotonic()), 1))

    def _next_alert_id(self) -> int:
        self._alert_id += 1
        return self._alert_id

    def _queue(self, kind: str, message: str) -> int:
        alert_id = self._next_alert_id()
        self.alerts.appendleft({"id": alert_id, "kind": kind, "message": message, "time": time.time(),
                                "answer": None})
        return alert_id

    def add_reading(self, points, frame_width, phone_box=None) -> None:
        self.feed.add(points, frame_width, phone_box)

    def calibrate(self) -> dict:
        with self.lock:
            if self.calibration["active"]:
                return {"ok": False, "error": "Calibration is already running."}
            if not self.feed.connected():
                return {"ok": False, "error": "The camera isn't connected. Allow camera access in the browser."}
            self.calibration = {"active": True, "phase": "settle", "progress": 0.0, "error": None}
        threading.Thread(target=self._calibrate, daemon=True, name="calibrate").start()
        return {"ok": True}

    def _calibrate(self) -> None:
        start = time.monotonic()
        while (elapsed := time.monotonic() - start) < SETTLE_S + CALIBRATION_S:
            with self.lock:
                in_settle = elapsed < SETTLE_S
                self.calibration["phase"] = "settle" if in_settle else "measure"
                self.calibration["progress"] = 0.0 if in_settle else (elapsed - SETTLE_S) / CALIBRATION_S
            time.sleep(0.1)
        samples = [s.features for s in self.feed.recent(CALIBRATION_S) if s.features is not None]
        with self.lock:
            if len(samples) < MIN_CALIBRATION_SAMPLES:
                self.calibration = {
                    "active": False, "phase": None, "progress": 0.0,
                    "error": "Couldn't see your head and both shoulders clearly. Sit so your upper "
                             "body is in frame, with good lighting, and try again.",
                }
                self.study.record("calibration", ok=False, samples=len(samples))
                return
            cal = calibrate(samples)
            cal["calibrated_at"] = time.time()
            cal["samples"] = len(samples)
            save_calibration(cal, self.home)
            self.monitor.set_calibration(cal)
            self.calibration = {"active": False, "phase": "done", "progress": 1.0, "error": None}
            self.study.record("calibration", ok=True, **cal)

    def set_paused(self, paused: bool) -> None:
        with self.lock:
            self.monitor.set_paused(paused)
            self.study.record("pause" if paused else "resume")

    def update_settings(self, changes: dict) -> None:
        with self.lock:
            if self.study.locked:
                raise Conflict("Settings are fixed during this study session.")
            self.settings.update(changes)
            save_settings(self.settings, self.home)
            self.study.record("settings", changes={k: getattr(self.settings, k) for k in changes})

    def test_alert(self) -> None:
        with self.lock:
            alert_id = self._queue("test", "This is what a Desk Buddy reminder looks like.")
            self.study.record("test_reminder", id=alert_id)

    def reset_stats(self) -> None:
        with self.lock:
            self.monitor.reset_stats()
            self.study.record("reset_stats")

    def join_study(self, participant: str, utc_offset_min: int) -> None:
        with self.lock:
            self.study.join(participant, utc_offset_min, self.settings, self.monitor.calibration)
            self._block_changed()

    def start_visit(self, utc_offset_min: int) -> None:
        with self.lock:
            self.study.start_visit(utc_offset_min, (self.monitor.calibration or {}).get("calibrated_at"))

    def leave_study(self, delete: bool) -> None:
        with self.lock:
            self.study.leave(self.settings, delete)
            self._block_changed()

    def feedback(self, alert_id: int, answer: str) -> None:
        if answer not in FEEDBACK_ANSWERS:
            raise ValueError(f"answer must be one of {', '.join(FEEDBACK_ANSWERS)}")
        with self.lock:
            alert = next((a for a in self.alerts if a["id"] == alert_id and a["kind"] != "test"), None)
            if alert is None:
                raise LookupError("That reminder isn't listed any more.")
            alert["answer"] = answer
            self.study.record("feedback", id=alert_id, kind=alert["kind"], answer=answer,
                              delay_s=round(time.time() - alert["time"], 1))

    def delivered(self, alert_id: int, notification: bool, sound: bool, visible: bool) -> None:
        with self.lock:
            self.study.record("delivered", id=alert_id, notification=notification, sound=sound, visible=visible)

    def start_block(self, condition: str) -> None:
        with self.lock:
            if not self.feed.connected():
                raise Conflict("Their camera isn't connected. Open Desk Buddy on their computer first.")
            if self.monitor.calibration is None:
                raise Conflict("They haven't calibrated yet.")
            self.study.start_block(condition, self.settings)
            self._block_changed()

    def end_block(self) -> None:
        with self.lock:
            if self.study.block is None:
                raise Conflict("No block is running.")
            self.study.end_block(self.settings, "ended")
            self._block_changed()

    def mark(self, note: str) -> None:
        with self.lock:
            self.study.record("mark", note=note)

    def research_status(self) -> dict:
        with self.lock:
            m = self.monitor
            return {"connected": self.feed.connected(), "status": m.status, "paused": m.paused,
                    "calibrated_at": (m.calibration or {}).get("calibrated_at"), **self.study.live()}

    def _follow_schedule(self) -> None:
        try:
            change = self.study.schedule_change()
            if change is None:
                return
            condition, day = change
            self.study.end_block(self.settings, "schedule")
            if condition is not None:
                self.study.start_block(condition, self.settings, manual=False, day=day)
        except (ValueError, LookupError, OSError) as e:
            # a bad study file must never stop judging
            print(f"Couldn't follow the study schedule for this session: {e}")
        self._block_changed()

    def _block_changed(self) -> None:
        save_settings(self.settings, self.home)
        # episodes don't straddle blocks
        self.monitor.reset_episodes()

    def status(self) -> dict:
        now = time.monotonic()
        with self.lock:
            m, s = self.monitor, self.settings
            j = m.last
            idle = m.status in ("away", "paused", "no_feed")
            return {
                "status": m.status,
                "paused": m.paused,
                "calibrated": m.calibration is not None,
                "calibrated_at": (m.calibration or {}).get("calibrated_at"),
                "reference": {"head_height": m.calibration["head_height"]} if m.calibration else None,
                "calibration": dict(self.calibration),
                "posture_elapsed": 0 if idle else m.posture.elapsed(now),
                "phone_elapsed": 0 if idle else m.phone.elapsed(now),
                "judgment": None if j is None else {
                    "posture": j.posture, "phone": j.phone, "source": j.source,
                    "posture_probs": j.posture_probs, "phone_prob": j.phone_prob,
                    "posture_text": j.posture_text, "phone_text": j.phone_text,
                    "latency_ms": round(j.latency_ms, 1),
                },
                "stats": {
                    "monitored_s": m.monitored_s, "bad_posture_s": m.bad_posture_s, "phone_s": m.phone_s,
                    "posture_alerts": m.posture.alerts, "phone_pickups": m.phone.count,
                    "phone_alerts": m.phone.alerts,
                },
                "alerts": [dict(a) for a in self.alerts],
                "laya": self.laya.status,
                "feed": {"connected": self.feed.connected(), "rate": self.feed.rate()},
                "settings": asdict(s),
                "study": self.study.status((m.calibration or {}).get("calibrated_at")),
            }
