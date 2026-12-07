from desk_buddy.config import Settings
from desk_buddy.judge import Judgment
from desk_buddy.monitor import Episode, Monitor, human_time
from desk_buddy.posture import Features

UPRIGHT = Features(head_height=0.75, shoulder_width=0.3, shoulder_tilt=0.0, head_pitch=0.2)
CAL = {"head_height": 0.75, "shoulder_width": 0.3, "shoulder_tilt": 0.0, "head_pitch": 0.2}


class ScriptedJudge:

    def __init__(self):
        self.posture, self.phone, self.calls = "upright", False, 0

    def __call__(self, obs, phone, check_phone):
        self.calls += 1
        return Judgment(posture=self.posture, phone=self.phone, source="laya")


def make(**settings):
    s = Settings(slouch_delay_s=10, phone_delay_s=5, alert_cooldown_s=30, grace_s=3, **settings)
    judge, alerts = ScriptedJudge(), []
    m = Monitor(s, judge, lambda kind, msg: alerts.append((kind, msg)))
    m.set_calibration(dict(CAL))
    return m, judge, alerts


def run(m, start, end, present=True, features=UPRIGHT, phone=None):
    for t in range(start, end):
        m.tick(present, features, phone, float(t))


def test_alerts_after_sustained_slouch_then_repeats_after_cooldown():
    m, judge, alerts = make()
    judge.posture = "slouching"
    run(m, 0, 10)
    assert alerts == []
    run(m, 10, 11)
    assert alerts == [("posture", "You've been slouching for 10 s. Sit back and lift your head.")]
    run(m, 11, 40)
    assert len(alerts) == 1
    run(m, 40, 41)
    assert len(alerts) == 2
    assert m.status == "slouching"


def test_brief_correction_within_grace_keeps_the_timer():
    m, judge, alerts = make()
    judge.posture = "slouching"
    run(m, 0, 6)
    judge.posture = "upright"
    run(m, 6, 8)  # 2 s upright, under the 3 s grace
    judge.posture = "slouching"
    run(m, 8, 11)
    assert len(alerts) == 1


def test_longer_correction_resets_the_timer():
    m, judge, alerts = make()
    judge.posture = "slouching"
    run(m, 0, 6)
    judge.posture = "upright"
    run(m, 6, 12)
    judge.posture = "slouching"
    run(m, 12, 21)
    assert alerts == []
    assert m.posture.elapsed(20.0) == 8


def test_leaving_resets_and_reports_away():
    m, judge, alerts = make()
    judge.posture = "slouching"
    run(m, 0, 8)
    run(m, 8, 9, present=False)
    assert m.status == "away"
    assert m.posture.since is None


def test_hidden_shoulders_hold_the_timer():
    m, judge, alerts = make()
    judge.posture = "slouching"
    run(m, 0, 5)
    run(m, 5, 7, features=None)
    assert m.status == "unclear"
    assert m.posture.since == 0.0


def test_pause_stops_judging_and_alerts():
    m, judge, alerts = make()
    judge.posture = "slouching"
    m.set_paused(True)
    run(m, 0, 30)
    assert (m.status, judge.calls, alerts) == ("paused", 0, [])
    m.set_paused(False)
    run(m, 30, 41)
    assert len(alerts) == 1


def test_uncalibrated_does_nothing():
    m, judge, alerts = make()
    m.set_calibration(None)
    run(m, 0, 30)
    assert (m.status, judge.calls) == ("uncalibrated", 0)


def test_phone_use_alert_and_pickup_count():
    m, judge, alerts = make()
    judge.phone = True
    run(m, 0, 5)
    assert m.status == "phone"
    run(m, 5, 6)
    assert alerts == [("phone", "You've been on your phone for 5 s. Time to refocus?")]
    judge.phone = False
    run(m, 6, 12)
    judge.phone = True
    run(m, 12, 15)
    assert m.phone.count == 2


def test_stats_accumulate():
    m, judge, alerts = make()
    run(m, 0, 5)
    judge.posture = "leaning_in"
    run(m, 5, 10)
    assert m.monitored_s == 9
    assert m.bad_posture_s == 5


def test_zero_delay_alerts_immediately():
    e = Episode()
    assert e.update(True, 0.0, delay=0, grace=1, cooldown=10)


def test_human_time():
    assert human_time(20) == "20 s"
    assert human_time(60) == "1 min"
    assert human_time(95) == "1 min 35 s"


def test_tick_reports_the_judgment_only_when_it_judged():
    m, judge, _ = make()
    judge.posture = "slouching"
    judged = m.tick(True, UPRIGHT, None, 0.0)
    assert judged.status == "slouching" and judged.judgment.posture == "slouching"
    assert judged.deviation.head_drop == 0 and judged.observation.head == 0
    for tick in (m.tick(True, None, None, 1.0), m.tick(False, None, None, 2.0), m.no_feed()):
        assert tick.judgment is None and tick.deviation is None and tick.observation is None
    assert [t.status for t in (m.tick(True, None, None, 3.0), m.no_feed())] == ["unclear", "no_feed"]


def test_running_tells_an_episode_at_zero_from_no_episode():
    m, judge, _ = make()
    assert m.posture.running(0.0) is None
    judge.posture = "slouching"
    m.tick(True, UPRIGHT, None, 5.0)
    assert m.posture.running(5.0) == 0.0  # the first bad second
    m.reset_episodes()
    assert m.posture.running(6.0) is None
