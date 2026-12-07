import csv
import io
import json
import zipfile

import pytest

from desk_buddy import export, study
from desk_buddy.config import Settings
from desk_buddy.monitor import Monitor

from test_monitor import CAL, UPRIGHT, ScriptedJudge
from test_study import T0, Clock


class Sim:
    """Drives the real Monitor and Study second by second."""

    def __init__(self, tmp_path, offset=0):
        self.clock = Clock()
        self.root = tmp_path / "study"
        study.create_participant(self.root, "P01", self.clock)
        self.settings = Settings(grace_s=3)
        self.study = study.Study(self.root, tmp_path / "users" / "s1", self.clock)
        self.study.join("P01", offset, self.settings, CAL)
        self.study.start_visit(offset, None)
        self.judge = ScriptedJudge()
        self.monitor = Monitor(self.settings, self.judge, self.alert)
        self.monitor.set_calibration(dict(CAL))
        self.alert_id = 0

    def alert(self, kind, message):
        self.alert_id += 1
        self.study.record("reminder", id=self.alert_id, kind=kind, message=message, delivered=self.study.delivers,
                          asked=self.study.delivers and self.study.asks_feedback, episode_s=0)

    def run(self, seconds, posture="upright", present=True):
        self.judge.posture = posture
        for _ in range(seconds):
            now = self.clock.now
            tick = self.monitor.tick(present, UPRIGHT, None, now)
            m = self.monitor
            rec = self.study.tick(tick, True, None, m.posture.running(now), m.phone.running(now), 15.0)
            self.study.write(rec)
            self.clock.now += 1
        return self

    def block(self, name):
        self.study.start_block(name, self.settings)
        self.monitor.reset_episodes()
        return self

    def end(self):
        self.study.end_block(self.settings, "ended")
        self.monitor.reset_episodes()
        return self

    def analyze(self, **params):
        analysis = {**study.load_protocol(self.root)["analysis"], **params}
        return export.analyze("P01", export.read_log(study.log_path(self.root, "P01")), analysis)


def posture_episodes(result):
    return [ep for ep in result.episodes if ep.kind == "posture"]


def row(result, scope, key):
    return next(r for r in result.summary if r["scope"] == scope and r["key"] == key)


def test_a_corrected_slouch_after_a_reminder(tmp_path):
    sim = Sim(tmp_path).block("frequent")  # reminder after 10 s
    sim.run(15, "slouching").run(10)
    (ep,) = posture_episodes(sim.analyze())
    assert ep.start == T0 and ep.end_reason == "corrected"
    assert ep.corrected_at == T0 + 15 and ep.duration_s == 15
    assert ep.first_reminder_t - ep.start == 10 and ep.first_reminder_delivered is True
    assert ep.response_s == 5
    assert export.episode_row(ep)["posture_type"] == "slouching"


def test_a_brief_correction_within_grace_is_one_episode(tmp_path):
    sim = Sim(tmp_path).block("frequent")
    sim.run(5, "slouching").run(2).run(5, "slouching").run(6)
    (ep,) = posture_episodes(sim.analyze())
    assert ep.corrected_at == T0 + 12  # the first upright second of the run that ended it


def test_leaving_after_a_reminder_isnt_a_correction(tmp_path):
    sim = Sim(tmp_path).block("frequent")
    sim.run(12, "slouching").run(3, present=False)
    result = sim.analyze()
    (ep,) = posture_episodes(result)
    assert ep.end_reason == "away" and ep.response_s is None
    (effect,) = [r for r in result.effect if r["kind"] == "posture"]
    assert (effect["n_reminded"], effect["n_censored"], effect["median_response_s"]) == (1, 1, None)


def test_effect_compares_reminders_with_the_same_moment_when_reminders_are_off(tmp_path):
    sim = Sim(tmp_path)
    sim.block("off").run(25, "slouching").run(5).end()  # unprompted: sits up after 25 s
    sim.block("moderate").run(22, "slouching").run(5).end()  # reminded at 20 s, sits up 2 s later
    sim.block("frequent").run(13, "slouching").run(5).end()  # reminded at 10 s, sits up 3 s later
    effect = {r["condition"]: r for r in sim.analyze().effect if r["kind"] == "posture"}
    moderate, frequent = effect["moderate"], effect["frequent"]
    assert (moderate["delay_s"], moderate["median_response_s"], moderate["off_median_response_s"]) == (20, 2, 5)
    assert (frequent["delay_s"], frequent["median_response_s"], frequent["off_median_response_s"]) == (10, 3, 15)
    assert moderate["off_n"] == 1 and moderate["corrected_within_window_pct"] == 100.0


def test_reminders_off_blocks_count_suppressed_reminders(tmp_path):
    sim = Sim(tmp_path).block("off")
    sim.run(25, "slouching").run(5)
    block = row(sim.analyze(), "block", 1)
    assert (block["posture_reminders"], block["suppressed_reminders"], block["unanswered"]) == (0, 1, 0)
    assert block["condition"] == "off"


def test_overall_slouching_per_block_and_condition(tmp_path):
    sim = Sim(tmp_path).block("sparse")
    sim.run(30, "slouching").run(60).run(5, "slouching").run(5).end()
    result = sim.analyze(reference_episode_s=20)
    block = row(result, "block", 1)
    assert block["judged_s"] == 100 and block["slouching_s"] == 35
    assert (block["good_pct"], block["bad_posture_pct"]) == (65.0, 35.0)
    assert block["slouch_min_per_hour"] == 21.0
    assert (block["posture_episodes"], block["sustained_episodes"]) == (2, 1)  # only the 30 s one is >= 20 s
    assert block["laya_rule_agree_pct"] == 65.0  # the scripted judge's slouches aren't the rule's
    assert row(result, "condition", "sparse")["judged_s"] == 100


def test_upright_after_measures_how_long_a_correction_lasts(tmp_path):
    sim = Sim(tmp_path).block("sparse")
    sim.run(5, "slouching").run(20).run(5, "slouching").run(5)
    first, second = posture_episodes(sim.analyze())
    assert first.upright_after_s == 20 and second.upright_after_s is None


def test_feedback_and_receipts_are_joined_to_their_reminder(tmp_path):
    sim = Sim(tmp_path).block("frequent")
    sim.run(11, "slouching")
    sim.study.record("delivered", id=1, notification=True, sound=False, visible=False)
    sim.study.record("feedback", id=1, kind="posture", answer="right", delay_s=4.0)
    sim.run(5)
    result = sim.analyze()
    (reminder,) = map(export.reminder_row, result.reminders)
    receipt = (reminder["receipt_notification"], reminder["receipt_sound"])
    assert (reminder["answer"], *receipt) == ("right", True, False)
    assert reminder["corrected_after_s"] == 1 and reminder["episode_end_reason"] == "corrected"
    block = row(result, "block", 1)
    assert (block["answered_right"], block["unanswered"], block["self_precision_pct"]) == (1, 0, 100.0)


def test_visits_on_different_days_get_their_own_rows(tmp_path):
    sim = Sim(tmp_path, offset=-300)
    sim.run(10, "slouching").run(10)
    sim.clock.now += 86_400
    sim.study.start_visit(-300, None)
    sim.run(20)
    result = sim.analyze()
    visits = [r for r in result.summary if r["scope"] == "visit"]
    days = [r["key"] for r in result.summary if r["scope"] == "day"]
    assert [v["judged_s"] for v in visits] == [20, 20]
    assert days == ["2026-11-22", "2026-11-23"]  # 09:00 local at UTC-5 on both days


def test_local_days_use_each_visits_offset(tmp_path):
    sim = Sim(tmp_path, offset=-15 * 60)  # 14:00 UTC is 23:00 the previous day, 15 h behind
    sim.run(3)
    assert [r["key"] for r in sim.analyze().summary if r["scope"] == "day"] == ["2026-11-21"]


def test_a_cut_off_last_line_is_skipped(tmp_path):
    sim = Sim(tmp_path).run(3)
    with study.log_path(sim.root, "P01").open("a") as f:
        f.write('{"t": 1, "type": "ti')
    assert row(sim.analyze(), "visit", f"{sim.study.session}#1")["logged_s"] == 3


def read_zip(data):
    zf = zipfile.ZipFile(io.BytesIO(data))
    return zf, {name: list(csv.DictReader(io.StringIO(zf.read(name).decode()))) for name in zf.namelist()
                if name.endswith(".csv")}


def test_a_participants_zip_has_every_table_and_the_raw_log(tmp_path):
    sim = Sim(tmp_path).block("frequent")
    sim.run(15, "slouching").run(10)
    out = io.BytesIO()
    export.participant_zip(sim.root, "P01", out)
    zf, tables = read_zip(out.getvalue())
    assert sorted(zf.namelist()) == sorted(f"P01/{n}" for n in (
        "ticks.csv", "episodes.csv", "reminders.csv", "events.csv", "summary.csv", "effect.csv", "log.jsonl"))
    assert tuple(zf.read("P01/ticks.csv").decode().splitlines()[0].split(",")) == export.TICK_COLUMNS
    assert len(tables["P01/ticks.csv"]) == 25
    assert tables["P01/ticks.csv"][0]["time_utc"] == "2026-11-22T14:00:00.000Z"
    assert tables["P01/reminders.csv"][0]["kind"] == "posture"
    assert {e["type"] for e in tables["P01/events.csv"]} >= {"join", "visit_start", "block_start"}
    assert json.loads(tables["P01/events.csv"][0]["details"])["notice_version"] == study.NOTICE_VERSION


def test_the_study_zip_combines_participants_and_skips_withdrawn_ones(tmp_path):
    sim = Sim(tmp_path).block("off")
    sim.run(25, "slouching").run(5).end()
    study.create_participant(sim.root, "P02", sim.clock)
    study.withdraw(sim.root, "P02", sim.clock)
    out = io.BytesIO()
    export.study_zip(sim.root, out)
    zf, tables = read_zip(out.getvalue())
    assert not any(name.startswith("P02/") for name in zf.namelist())
    assert {r["participant"] for r in tables["all_summary.csv"]} == {"P01"}
    assert [(r["participant"], r["key"]) for r in tables["by_condition.csv"]] == [("P01", "off")]
    assert len(tables["all_episodes.csv"]) == 1
    assert json.loads(zf.read("protocol.json")) == study.load_protocol(sim.root)


@pytest.mark.parametrize("columns", [export.SUMMARY_COLUMNS, export.EFFECT_COLUMNS, export.EPISODE_COLUMNS])
def test_rows_fill_every_column(tmp_path, columns):
    sim = Sim(tmp_path).block("off").run(25, "slouching").run(5).end().block("moderate")
    sim.run(22, "slouching").run(5)
    result = sim.analyze()
    rows = {export.SUMMARY_COLUMNS: result.summary, export.EFFECT_COLUMNS: result.effect,
            export.EPISODE_COLUMNS: [export.episode_row(e) for e in result.episodes]}[columns]
    assert rows and all(set(r) == set(columns) for r in rows)
