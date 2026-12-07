from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from .config import Settings
from .judge import Judgment
from .posture import Deviation, Features, Observation, deviation, observe

POSTURE_MESSAGES = {
    "slouching": "You've been slouching for {t}. Sit back and lift your head.",
    "leaning_in": "You've been leaning toward the screen for {t}. Sit back a little.",
    "tilted": "You've been leaning to one side for {t}. Level your shoulders.",
}
PHONE_MESSAGE = "You've been on your phone for {t}. Time to refocus?"

# shorter phone episodes aren't counted as pickups
MIN_PICKUP_S = 2.0
JUDGE_INTERVAL_S = 1.0


def human_time(seconds: float) -> str:
    seconds = int(round(seconds))
    if seconds < 60:
        return f"{seconds} s"
    m, s = divmod(seconds, 60)
    return f"{m} min {s} s" if s else f"{m} min"


@dataclass
class Episode:

    since: float | None = None
    last_active: float | None = None
    last_alert: float | None = None
    counted: bool = False
    count: int = 0
    alerts: int = 0

    def update(self, active: bool, now: float, delay: float, grace: float, cooldown: float) -> bool:
        """True when an alert is due."""
        if active:
            if self.since is None:
                self.since, self.last_alert, self.counted = now, None, False
            self.last_active = now
        elif self.since is not None and now - self.last_active > grace:
            self.since = None
        if self.since is None or not active:
            return False

        elapsed = now - self.since
        if not self.counted and elapsed >= MIN_PICKUP_S:
            self.count += 1
            self.counted = True
        if elapsed >= delay and (self.last_alert is None or now - self.last_alert >= cooldown):
            self.last_alert = now
            self.alerts += 1
            return True
        return False

    def elapsed(self, now: float) -> float:
        return now - self.since if self.since is not None else 0.0

    def running(self, now: float) -> float | None:
        return now - self.since if self.since is not None else None

    def reset(self) -> None:
        self.since = None


@dataclass
class Tick:
    """Judgment fields are set only on judged ticks, never carried over."""

    status: str
    judgment: Judgment | None = None
    deviation: Deviation | None = None
    observation: Observation | None = None


JudgeFn = Callable[[Observation, str | None, bool], Judgment]
AlertFn = Callable[[str, str], None]


class Monitor:
    def __init__(self, settings: Settings, judge: JudgeFn, alert: AlertFn):
        self.settings = settings
        self.judge = judge
        self.alert = alert
        self.calibration: dict[str, float] | None = None
        self.paused = False
        self.status = "uncalibrated"
        self.last: Judgment | None = None
        self.posture = Episode()
        self.phone = Episode()
        self.monitored_s = self.bad_posture_s = self.phone_s = 0.0
        self._last_tick: float | None = None

    def set_paused(self, paused: bool) -> None:
        self.paused = paused
        if paused:
            self.status = "paused"
        self.reset_episodes()

    def set_calibration(self, cal: dict[str, float] | None) -> None:
        self.calibration = cal
        if not self.paused:
            self.status = "starting" if cal else "uncalibrated"
        self.reset_episodes()

    def no_feed(self) -> Tick:
        if not self.paused:
            self.status = "no_feed"
        self.reset_episodes()
        return Tick(self.status)

    def reset_stats(self) -> None:
        self.monitored_s = self.bad_posture_s = self.phone_s = 0.0
        self.posture.count = self.posture.alerts = self.phone.count = self.phone.alerts = 0

    def reset_episodes(self) -> None:
        self.posture.reset()
        self.phone.reset()
        self._last_tick = None

    def tick(self, present: bool, features: Features | None, phone: str | None, now: float) -> Tick:
        """`present`: a person is in frame at all."""
        s = self.settings
        if self.paused:
            self.status = "paused"
            return Tick(self.status)
        if self.calibration is None:
            self.status = "uncalibrated"
            return Tick(self.status)
        if not present:
            self.status = "away"
            self.reset_episodes()
            return Tick(self.status)
        if features is None:
            # head or shoulders hidden: hold the timers
            self.status = "unclear"
            self._last_tick = None
            return Tick(self.status)

        dev = deviation(features, self.calibration)
        obs = observe(dev, s.sensitivity)
        j = self.judge(obs, phone, s.detect_phone)
        self.last = j

        dt = 0.0 if self._last_tick is None else min(now - self._last_tick, 3 * JUDGE_INTERVAL_S)
        self._last_tick = now
        self.monitored_s += dt
        if j.bad_posture:
            self.bad_posture_s += dt
        if j.phone:
            self.phone_s += dt

        if self.posture.update(j.bad_posture, now, s.slouch_delay_s, s.grace_s, s.alert_cooldown_s):
            msg = POSTURE_MESSAGES.get(j.posture, POSTURE_MESSAGES["slouching"])
            self.alert("posture", msg.format(t=human_time(self.posture.elapsed(now))))
        if self.phone.update(j.phone, now, s.phone_delay_s, s.grace_s, s.alert_cooldown_s):
            self.alert("phone", PHONE_MESSAGE.format(t=human_time(self.phone.elapsed(now))))

        self.status = "phone" if j.phone else (j.posture if j.bad_posture else "good")
        return Tick(self.status, j, dev, obs)
