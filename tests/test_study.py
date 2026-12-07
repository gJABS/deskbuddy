import copy
import json
from collections import Counter

import pytest

from desk_buddy import study
from desk_buddy.config import Settings
from desk_buddy.judge import Judgment
from desk_buddy.monitor import Tick
from desk_buddy.posture import Deviation, Observation

KEY = "a research key that is long enough"
T0 = 1_795_356_000.0  # 2026-11-22 14:00 UTC


class Clock:
    def __init__(self, now=T0):
        self.now = now

    def __call__(self):
        return self.now


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def root(tmp_path):
    return tmp_path / "study"


def join(root, tmp_path, clock, pid="P01", session="browser-a", settings=None):
    if study.load_participant(root, pid) is None:
        study.create_participant(root, pid, clock)
    s = study.Study(root, tmp_path / "users" / session, clock)
    s.join(pid, 0, settings or Settings(), None)
    return s


def log(root, pid="P01"):
    return [json.loads(line) for line in study.log_path(root, pid).read_text().splitlines()]


@pytest.mark.parametrize("pid", ["../x", "P 1", "", "x" * 33, None, "P01/../P02"])
def test_participant_ids_must_be_safe_folder_names(root, pid):
    with pytest.raises(ValueError):
        study.create_participant(root, pid)
    assert not root.exists() or not any(root.iterdir())


def test_an_invite_works_only_for_its_participant_and_key():
    invite = study.invite_code(KEY, "P01")
    assert study.check_invite(KEY, invite) == "P01"
    assert study.check_invite("another key that is long enough", invite) is None
    assert study.check_invite(KEY, "P02." + invite.split(".")[1]) is None
    assert study.check_invite(KEY, invite[:-1] + ("0" if invite[-1] != "0" else "1")) is None
    assert study.check_invite(KEY, None) is None
    assert study.check_invite(KEY, "../x.abc") is None


@pytest.mark.parametrize("n", [2, 3, 4, 5])
def test_condition_orders_form_a_balanced_latin_square(n):
    conditions = list("ABCDE"[:n])
    rows = [study.condition_order(conditions, k) for k in range(n if n % 2 == 0 else 2 * n)]
    for row in rows:
        assert sorted(row) == conditions
    for position in range(n):
        assert Counter(row[position] for row in rows) == Counter({c: len(rows) // n for c in conditions})
    # Every condition directly follows every other one equally often, so carry-over effects balance out.
    pairs = Counter((a, b) for row in rows for a, b in zip(row, row[1:]))
    assert len(set(pairs.values())) == 1 and len(pairs) == n * (n - 1)


def test_participants_get_successive_rows_of_the_square(root, clock):
    orders = [study.create_participant(root, f"P0{i}", clock)["order"] for i in range(1, 5)]
    assert len({tuple(o) for o in orders}) == 4
    assert study.suggest_id(root) == "P05"
    with pytest.raises(study.Conflict):
        study.create_participant(root, "P01", clock)


def test_the_template_is_used_until_a_protocol_is_saved(root, clock):
    assert study.load_protocol(root) == study.DEFAULT_PROTOCOL
    assert not study.protocol_saved(root)
    mine = copy.deepcopy(study.DEFAULT_PROTOCOL)
    mine["conditions"]["frequent"]["settings"]["slouch_delay_s"] = "5"
    saved = study.save_protocol(root, mine, clock)
    assert saved["conditions"]["frequent"]["settings"]["slouch_delay_s"] == 5.0  # coerced like the Settings panel
    assert study.protocol_saved(root) and study.load_protocol(root) == saved
    history = (root / study.PROTOCOL_HISTORY_FILE).read_text().splitlines()
    assert [json.loads(line)["t"] for line in history] == [T0]


def broken(change):
    protocol = copy.deepcopy(study.DEFAULT_PROTOCOL)
    change(protocol)
    return protocol


@pytest.mark.parametrize("protocol, message", [
    (broken(lambda p: p["conditions"]["off"]["settings"].update(sensitivity="extreme")), "'off': sensitivity"),
    (broken(lambda p: p["conditions"]["off"]["settings"].update(slouch_delay_s=-1)), "can't be negative"),
    (broken(lambda p: p["conditions"]["off"]["settings"].update(volume=3)), "unknown setting 'volume'"),
    (broken(lambda p: p["conditions"]["off"].update(vibrate=True)), "unknown field 'vibrate'"),
    (broken(lambda p: p["conditions"]["off"].update(reminders="no")), "reminders must be true or false"),
    (broken(lambda p: p["conditions"].update({"bad name": {}})), "condition name"),
    (broken(lambda p: p.update(conditions={})), "at least one condition"),
    (broken(lambda p: p["analysis"].update(response_window_s=0)), "response_window_s"),
    (broken(lambda p: p["analysis"].update(window=3)), "unknown analysis parameter"),
    (broken(lambda p: p.update(recalibrate_daily="yes")), "recalibrate_daily"),
    (broken(lambda p: p.update(ollama_host="http://x")), "unknown protocol field"),
    ("not an object", "JSON object"),
])
def test_bad_protocols_are_refused_with_the_field_named(root, protocol, message):
    with pytest.raises(ValueError, match=message):
        study.save_protocol(root, protocol)
    assert not study.protocol_saved(root)


def test_a_condition_still_in_a_plan_cant_be_removed(root, clock):
    study.create_participant(root, "P01", clock)
    only_off = broken(lambda p: p.update(conditions={"off": p["conditions"]["off"]}))
    with pytest.raises(ValueError, match="P01's plan still uses"):
        study.save_protocol(root, only_off, clock)


def test_plans_are_checked_against_the_protocol(root, clock):
    study.create_participant(root, "P01", clock)
    with pytest.raises(ValueError, match="unknown condition 'loud'"):
        study.update_plan(root, "P01", order=["off", "loud"])
    with pytest.raises(ValueError, match="must look like"):
        study.update_plan(root, "P01", schedule={"Monday": "off"})
    with pytest.raises(ValueError, match="unknown condition"):
        study.update_plan(root, "P01", schedule={"2026-11-30": "loud"})
    record = study.update_plan(root, "P01", order=["off", "sparse"],
                               schedule={"2026-12-01": "off", "2026-11-30": "moderate"})
    assert record["order"] == ["off", "sparse"]
    assert list(record["schedule"]) == ["2026-11-30", "2026-12-01"]
    with pytest.raises(study.NotEnrolled):
        study.update_plan(root, "P09", order=["off"])


def test_nothing_is_logged_for_a_browser_that_never_joined(root, tmp_path, clock):
    s = study.Study(root, tmp_path / "users" / "visitor", clock)
    s.record("mark", note="hello")
    assert s.tick(Tick("good"), True, None, None, None, 15.0) is None
    assert s.status(None) is None
    assert not root.exists()
    assert not (tmp_path / "users" / "visitor").exists()


def test_joining_starts_the_log_and_survives_a_restart(root, tmp_path, clock):
    s = join(root, tmp_path, clock)
    s.start_visit(-300, None)
    first = log(root)
    assert [r["type"] for r in first] == ["join", "visit_start"]
    assert first[0]["notice_version"] == study.NOTICE_VERSION and first[0]["first"] is True
    assert first[1]["visit"] == 1 and first[1]["session"] == s.session != "browser-a"
    assert study.load_participant(root, "P01")["joined"] == T0

    again = study.Study(root, tmp_path / "users" / "browser-a", clock)
    assert again.participant == "P01" and again.visit == 1 and again.utc_offset_min == -300


def test_visits_are_counted_per_participant_and_nothing_is_overwritten(root, tmp_path, clock):
    s = join(root, tmp_path, clock)
    s.start_visit(0, None)
    clock.now += 86_400
    s.start_visit(0, None)
    other = join(root, tmp_path, clock, session="browser-b")  # the same person on another computer
    other.start_visit(0, None)
    visits = [(r["session"], r["visit"]) for r in log(root) if r["type"] == "visit_start"]
    assert visits == [(s.session, 1), (s.session, 2), (other.session, 1)]


def test_a_withdrawn_participant_is_gone_for_good(root, tmp_path, clock):
    s = join(root, tmp_path, clock)
    study.withdraw(root, "P01", clock)
    s.record("mark", note="after")
    assert not study.log_path(root, "P01").exists()  # never recreated by a session that was still open
    assert not s.enrolled
    assert study.load_participant(root, "P01")["withdrawn"] == T0
    with pytest.raises(study.NotEnrolled):
        join(root, tmp_path, clock, session="browser-b")
    assert not study.Study(root, tmp_path / "users" / "browser-a", clock).enrolled


def judged_tick(posture="slouching"):
    j = Judgment(posture=posture, phone=False, source="stored", posture_probs={"upright": 0.2, "slouching": 0.5},
                 phone_prob=0.3)
    return Tick(posture, j, Deviation(0.171234, 0.02, 1.43, 0.05), Observation(2, 0, False, False))


def test_tick_records_hold_both_deciders_and_the_measurements(root, tmp_path, clock):
    s = join(root, tmp_path, clock)
    rec = s.tick(judged_tick(), True, "desk", 12.04, None, 14.96)
    assert (rec["posture"], rec["rule"], rec["source"]) == ("slouching", "slouching", "stored")
    assert (rec["p_upright"], rec["p_slouching"], rec["phone_p"], rec["phone_place"]) == (0.2, 0.5, 0.3, "desk")
    assert (rec["head"], rec["head_drop"], rec["tilt"]) == (2, 0.1712, 1.43)
    assert (rec["posture_ep"], rec["phone_ep"], rec["rate"]) == (12.0, None, 15.0)
    guard = s.tick(Tick("away"), True, None, None, None, 15.0)
    assert "posture" not in guard and "head_drop" not in guard


def test_a_closed_tab_is_logged_once_not_every_second(root, tmp_path, clock):
    s = join(root, tmp_path, clock)
    assert s.tick(Tick("no_feed"), False, None, None, None, 0.0) is not None
    assert s.tick(Tick("no_feed"), False, None, None, None, 0.0) is None
    assert s.tick(Tick("good"), True, None, None, None, 15.0) is not None
    assert s.tick(Tick("good"), True, None, None, None, 15.0) is not None


def test_a_block_applies_its_condition_and_then_puts_settings_back(root, tmp_path, clock):
    settings = Settings(slouch_delay_s=45, sensitivity="high", sound_name="Bell")
    s = join(root, tmp_path, clock, settings=settings)
    s.start_block("frequent", settings)
    assert (settings.slouch_delay_s, settings.alert_cooldown_s, settings.sensitivity) == (10, 30, "medium")
    assert settings.sound_name == "Bell"  # not part of the condition
    assert s.locked and s.delivers and s.asks_feedback
    assert s.status(None)["block"] == {"number": 1, "started": T0, "cover_page": True, "lock_settings": True}

    s.end_block(settings, "ended")
    assert (settings.slouch_delay_s, settings.sensitivity) == (45, "high")
    assert not s.locked and s.block is None
    assert study.load_participant(root, "P01")["done"] == ["frequent"]
    start, end = [r for r in log(root) if r["type"].startswith("block")]
    assert start["block"] == 1 and start["condition"] == "frequent" and start["repeat"] is False
    assert start["settings"]["slouch_delay_s"] == 10 and start["switches"]["reminders"] is True
    assert end["reason"] == "ended"


def test_reminders_off_condition_logs_but_doesnt_deliver(root, tmp_path, clock):
    s = join(root, tmp_path, clock)
    s.start_block("off", Settings())
    assert not s.delivers and not s.asks_feedback


def test_block_numbers_continue_and_repeats_are_flagged(root, tmp_path, clock):
    settings = Settings()
    s = join(root, tmp_path, clock, settings=settings)
    for _ in range(2):
        s.start_block("sparse", settings)
        s.end_block(settings, "ended")
    starts = [r for r in log(root) if r["type"] == "block_start"]
    assert [(r["block"], r["repeat"]) for r in starts] == [(1, False), (2, True)]


def test_a_researchers_block_isnt_replaced_by_another(root, tmp_path, clock):
    settings = Settings()
    s = join(root, tmp_path, clock, settings=settings)
    s.start_block("off", settings)
    with pytest.raises(study.Conflict):
        s.start_block("sparse", settings)
    s.end_block(settings, "ended")
    with pytest.raises(ValueError, match="unknown condition"):
        s.start_block("nope", settings)


def test_the_field_schedule_starts_and_rolls_over_blocks(root, tmp_path, clock):
    settings = Settings()
    s = join(root, tmp_path, clock, settings=settings)
    study.update_plan(root, "P01", schedule={"2026-11-22": "off", "2026-11-23": "moderate"})
    assert s.schedule_change() == ("off", "2026-11-22")
    s.start_block("off", settings, manual=False, day="2026-11-22")
    clock.now += study.SCHEDULE_CHECK_S
    assert s.schedule_change() is None

    clock.now = T0 + 86_400  # the next local day
    assert s.schedule_change() == ("moderate", "2026-11-23")
    clock.now = T0 + 2 * 86_400  # nothing scheduled: the scheduled block should end
    assert s.schedule_change() == (None, "2026-11-24")


def test_a_researchers_block_takes_precedence_over_the_schedule(root, tmp_path, clock):
    settings = Settings()
    s = join(root, tmp_path, clock, settings=settings)
    study.update_plan(root, "P01", schedule={"2026-11-22": "off"})
    s.start_block("off", settings, manual=False, day="2026-11-22")
    s.start_block("frequent", settings)  # replaces the scheduled block
    assert s.block["condition"] == "frequent" and s.block["scheduled"] is None
    clock.now += study.SCHEDULE_CHECK_S
    assert s.schedule_change() is None
    s.end_block(settings, "ended")
    clock.now += study.SCHEDULE_CHECK_S
    assert s.schedule_change() is None  # ending it by hand doesn't hand over to the schedule today
    clock.now = T0 + 86_400
    study.update_plan(root, "P01", schedule={"2026-11-22": "off", "2026-11-23": "off"})
    assert s.schedule_change() == ("off", "2026-11-23")  # it picks up again the next day


def test_ending_a_scheduled_block_by_hand_stops_the_schedule_for_the_day(root, tmp_path, clock):
    settings = Settings()
    s = join(root, tmp_path, clock, settings=settings)
    study.update_plan(root, "P01", schedule={"2026-11-22": "off", "2026-11-23": "sparse"})
    s.start_block("off", settings, manual=False, day="2026-11-22")
    s.end_block(settings, "ended")
    for _ in range(3):
        clock.now += study.SCHEDULE_CHECK_S
        assert s.schedule_change() is None
    assert study.load_participant(root, "P01")["done"] == []  # a field day isn't a lab condition done
    clock.now = T0 + 86_400
    assert s.schedule_change() == ("sparse", "2026-11-23")


def test_the_schedule_uses_the_participants_local_date(root, tmp_path, clock):
    clock.now = T0 - 10 * 3600  # 2026-11-22 04:00 UTC, which is 23:00 on Nov 21 at UTC-5
    s = join(root, tmp_path, clock)
    s.start_visit(-300, None)
    study.update_plan(root, "P01", schedule={"2026-11-21": "off"})
    assert s.schedule_change() == ("off", "2026-11-21")


def test_recalibration_is_asked_for_on_a_new_day(root, tmp_path, clock):
    s = join(root, tmp_path, clock)
    assert s.status(T0 - 3600)["recalibrate"] is False
    assert s.status(T0 - 86_400)["recalibrate"] is True
    assert s.status(None)["recalibrate"] is False  # never calibrated: the page already asks for it
