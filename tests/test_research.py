import io
import json
import time
import zipfile

import pytest

from desk_buddy import config, study
from desk_buddy.server import create_app

from test_server import calibrate, make_hub, reading, session_id

KEY = "a research key that is long enough"


@pytest.fixture
def hub(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "HOME", tmp_path)
    hub = make_hub()
    yield hub
    hub.stop()


@pytest.fixture
def app(hub):
    return create_app(hub, research_key=KEY)


@pytest.fixture
def researcher(app):
    client = app.test_client()
    assert client.post("/api/research/login", json={"key": KEY}).status_code == 200
    return client


@pytest.fixture
def participant(app):
    client = app.test_client()
    client.get("/api/config")  # sets the session cookie first, as the page does
    return client


def invite(researcher, pid="P01"):
    r = researcher.post("/api/research/participants", json={"id": pid})
    assert r.status_code == 200, r.get_json()
    return r.get_json()["invite"]


def join(researcher, participant, pid="P01"):
    r = participant.post("/api/study/join", json={"invite": invite(researcher, pid), "utc_offset_min": -300})
    assert r.status_code == 200, r.get_json()
    assert participant.post("/api/study/visit", json={"utc_offset_min": -300}).status_code == 200


def log(tmp_path, pid="P01"):
    path = tmp_path / "study" / pid / study.LOG_FILE
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


def test_research_tools_are_off_without_a_key(hub):
    client = create_app(hub).test_client()
    assert client.get("/research").status_code == 404
    assert client.get("/api/research/participants").status_code == 404
    assert client.post("/api/research/login", json={"key": KEY}).status_code == 404
    assert client.post("/api/study/join", json={"invite": "P01.abc"}).status_code == 404
    assert client.get("/api/config").get_json()["research"] is False


def test_the_research_api_needs_the_key(app):
    client = app.test_client()
    assert client.get("/research").status_code == 200  # the page itself asks for the key
    assert client.get("/api/research/participants").status_code == 401
    assert client.post("/api/research/login", json={"key": "wrong"}).status_code == 403
    assert client.get("/api/research/participants").status_code == 401
    assert client.post("/api/research/login", json={"key": KEY}).status_code == 200
    assert client.get("/api/research/participants").status_code == 200
    client.post("/api/research/logout")
    assert client.get("/api/research/participants").status_code == 401


def test_a_key_link_serves_the_page_that_logs_in(app):
    # fetching the page alone mustn't log in; the page posts the key to the login route
    client = app.test_client()
    page = client.get(f"/research?key={KEY}")
    assert page.status_code == 200
    assert b"research.js" in page.data
    assert client.get("/api/research/participants").status_code == 401
    assert client.post("/api/research/login", json={"key": KEY}).status_code == 200
    assert client.get("/api/research/participants").status_code == 200


def test_the_research_login_expires(app, monkeypatch):
    client = app.test_client()
    client.post("/api/research/login", json={"key": KEY})
    later = time.time() + 13 * 3600
    monkeypatch.setattr(time, "time", lambda: later)
    assert client.get("/api/research/participants").status_code == 401


def test_nothing_is_written_for_visitors_who_never_join(participant, hub, tmp_path, monkeypatch):
    me = hub.get(session_id(participant))
    calibrate(participant, me, monkeypatch)
    participant.post("/api/test-alert")
    participant.post("/api/settings", json={"sensitivity": "high"})
    participant.post("/api/pause")
    me.tick()
    assert not (tmp_path / "study").exists()
    assert participant.get("/api/status").get_json()["study"] is None
    assert participant.get("/api/study/export").status_code == 404
    assert participant.post("/api/study/visit", json={"utc_offset_min": 0}).status_code == 404


def test_a_bad_invite_is_refused(researcher, participant, tmp_path):
    good = invite(researcher)
    for bad in ("P01.000000000000", "P02." + good.split(".")[1], "", None):
        assert participant.post("/api/study/join", json={"invite": bad}).status_code == 403
    assert participant.post("/api/study/join", json={"invite": good, "utc_offset_min": "east"}).status_code == 400
    assert log(tmp_path) == []


def test_joining_shows_the_study_on_the_page_and_logs_visits(researcher, participant, tmp_path):
    join(researcher, participant)
    st = participant.get("/api/status").get_json()["study"]
    assert (st["participant"], st["visit"], st["block"], st["ask_feedback"]) == ("P01", 1, None, True)
    assert participant.get("/api/config").get_json()["study"]["participant"] == "P01"
    participant.post("/api/study/visit", json={"utc_offset_min": -300})  # the page loaded again
    assert [r["visit"] for r in log(tmp_path) if r["type"] == "visit_start"] == [1, 2]


def test_rejoining_from_another_browser_adds_to_the_same_log(app, researcher, participant, tmp_path):
    join(researcher, participant)
    other = app.test_client()
    other.get("/api/config")
    code = researcher.get("/api/research/participants").get_json()["participants"][0]["invite"]
    assert other.post("/api/study/join", json={"invite": code, "utc_offset_min": 60}).status_code == 200
    assert len({r["session"] for r in log(tmp_path)}) == 2


def test_a_lab_session_from_start_to_download(researcher, participant, hub, tmp_path, monkeypatch):
    join(researcher, participant)
    me = hub.get(session_id(participant))
    calibrate(participant, me, monkeypatch)

    block = "/api/research/participants/P01/block"
    assert researcher.post(block, json={"condition": "frequent"}).status_code == 200
    st = participant.get("/api/status").get_json()
    assert st["study"]["block"]["cover_page"] is True
    assert "condition" not in st["study"]["block"]  # participants never see the condition's name
    assert st["settings"]["slouch_delay_s"] == 10
    assert participant.post("/api/settings", json={"slouch_delay_s": 60}).status_code == 409
    assert researcher.post("/api/research/participants/P01/block", json={"condition": "off"}).status_code == 409

    participant.post("/api/reading", json=reading())
    me.tick()
    participant.post("/api/test-alert")
    alert_id = participant.get("/api/status").get_json()["alerts"][0]["id"]
    assert participant.post("/api/study/feedback", json={"id": alert_id, "answer": "right"}).status_code == 404
    assert participant.post("/api/study/feedback", json={"id": 999, "answer": "right"}).status_code == 404
    assert participant.post("/api/study/feedback", json={"id": alert_id, "answer": "maybe"}).status_code == 400
    assert participant.post("/api/study/delivered", json={"id": alert_id, "notification": True, "sound": "yes",
                                                          "visible": False}).status_code == 400
    assert participant.post("/api/study/delivered", json={"id": alert_id, "notification": True, "sound": True,
                                                          "visible": False}).status_code == 204
    assert researcher.post("/api/research/participants/P01/mark", json={"note": "sync clap"}).status_code == 200
    assert researcher.delete("/api/research/participants/P01/block").status_code == 200
    assert participant.get("/api/status").get_json()["settings"]["slouch_delay_s"] == 20

    types = [r["type"] for r in log(tmp_path)]
    for expected in ("join", "visit_start", "calibration", "block_start", "tick", "test_reminder", "delivered",
                     "mark", "block_end"):
        assert expected in types
    rows = researcher.get("/api/research/participants").get_json()["participants"]
    assert rows[0]["done"] == ["frequent"] and rows[0]["live"]["connected"] is True
    assert rows[0]["next"] == next(c for c in rows[0]["order"] if c != "frequent")

    summary = researcher.get("/api/research/participants/P01/summary").get_json()
    assert any(r["scope"] == "block" and r["condition"] == "frequent" for r in summary["summary"])
    for client, url in ((researcher, "/api/research/participants/P01/export"), (participant, "/api/study/export"),
                        (researcher, "/api/research/export")):
        r = client.get(url)
        assert r.status_code == 200 and r.mimetype == "application/zip"
        assert "P01/ticks.csv" in zipfile.ZipFile(io.BytesIO(r.data)).namelist()


def test_a_block_needs_a_participant_with_desk_buddy_open(researcher, participant, hub, monkeypatch):
    assert researcher.post("/api/research/participants/P09/block", json={"condition": "off"}).status_code == 404
    invite(researcher)
    assert researcher.post("/api/research/participants/P01/block", json={"condition": "off"}).status_code == 409
    join(researcher, participant, "P02")
    r = researcher.post("/api/research/participants/P02/block", json={"condition": "off"})
    assert r.status_code == 409 and "camera" in r.get_json()["error"]
    calibrate(participant, hub.get(session_id(participant)), monkeypatch)
    assert researcher.post("/api/research/participants/P02/block", json={"condition": "nope"}).status_code == 400
    assert researcher.post("/api/research/participants/P02/block", json={"condition": "off"}).status_code == 200


def test_leaving_with_delete_removes_the_data_for_good(researcher, participant, tmp_path):
    join(researcher, participant)
    code = researcher.get("/api/research/participants").get_json()["participants"][0]["invite"]
    assert participant.post("/api/study/leave", json={"delete": True}).status_code == 200
    assert not (tmp_path / "study" / "P01" / study.LOG_FILE).exists()
    assert participant.get("/api/status").get_json()["study"] is None
    assert participant.post("/api/study/join", json={"invite": code}).status_code == 403


def test_leaving_without_delete_keeps_the_log(researcher, participant, tmp_path):
    join(researcher, participant)
    participant.post("/api/study/leave", json={})
    assert log(tmp_path)[-1]["type"] == "leave"


def test_a_researcher_can_delete_a_participant_who_is_online(researcher, participant, tmp_path):
    join(researcher, participant)
    assert researcher.delete("/api/research/participants/P01").status_code == 200
    assert participant.get("/api/status").get_json()["study"] is None
    assert not (tmp_path / "study" / "P01" / study.LOG_FILE).exists()
    rows = researcher.get("/api/research/participants").get_json()["participants"]
    assert rows[0]["withdrawn"] is not None
    assert researcher.get("/api/research/participants").get_json()["suggested_id"] == "P02"


def test_the_protocol_is_edited_from_the_research_page(researcher):
    got = researcher.get("/api/research/protocol").get_json()
    assert got["saved"] is False and got["protocol"] == study.DEFAULT_PROTOCOL
    bad = json.loads(json.dumps(got["protocol"]))
    bad["conditions"]["sparse"]["settings"]["grace_s"] = -2
    r = researcher.put("/api/research/protocol", json=bad)
    assert r.status_code == 400 and "'sparse'" in r.get_json()["error"]
    good = json.loads(json.dumps(got["protocol"]))
    good["conditions"]["frequent"]["settings"]["slouch_delay_s"] = 5
    r = researcher.put("/api/research/protocol", json=good)
    assert r.status_code == 200 and r.get_json()["saved"] is True
    assert researcher.get("/api/research/protocol").get_json()["protocol"]["conditions"]["frequent"]["settings"][
        "slouch_delay_s"] == 5


def test_plans_are_edited_and_checked(researcher):
    invite(researcher)
    url = "/api/research/participants/P01"
    assert researcher.put(url, json={"order": ["off", "nope"]}).status_code == 400
    assert researcher.put(url, json={"schedule": {"tomorrow": "off"}}).status_code == 400
    r = researcher.put(url, json={"order": ["off", "frequent"], "schedule": {"2026-11-30": "off"}})
    assert r.status_code == 200 and r.get_json()["participant"]["schedule"] == {"2026-11-30": "off"}
    assert researcher.put("/api/research/participants/P09", json={"order": []}).status_code == 404
    assert researcher.post("/api/research/participants", json={"id": "P01"}).status_code == 409
    assert researcher.post("/api/research/participants", json={"id": "../x"}).status_code == 400


def test_conditions_keep_the_order_researchers_gave_them(researcher):
    protocol = researcher.get("/api/research/protocol").get_json()["protocol"]
    assert list(protocol["conditions"]) == list(study.DEFAULT_PROTOCOL["conditions"])
    reordered = {**protocol, "conditions": dict(reversed(list(protocol["conditions"].items())))}
    researcher.put("/api/research/protocol", json=reordered)
    got = researcher.get("/api/research/protocol").get_json()["protocol"]
    assert list(got["conditions"]) == list(reversed(study.DEFAULT_PROTOCOL["conditions"]))


def test_ending_a_block_doesnt_start_the_scheduled_one_again(researcher, participant, hub, monkeypatch):
    # the schedule includes today
    monkeypatch.setattr(study, "SCHEDULE_CHECK_S", 0.0)
    join(researcher, participant)
    me = hub.get(session_id(participant))
    calibrate(participant, me, monkeypatch)
    today = study.local_day(time.time(), -300)
    assert researcher.put("/api/research/participants/P01", json={"schedule": {today: "off"}}).status_code == 200

    def tick():
        participant.post("/api/reading", json=reading())
        me.tick()
        return participant.get("/api/status").get_json()["study"]["block"]

    assert tick() is not None  # the scheduled block starts on its own
    assert researcher.delete("/api/research/participants/P01/block").status_code == 200
    assert tick() is None and tick() is None
    row = researcher.get("/api/research/participants").get_json()["participants"][0]
    assert (row["today_condition"], row["schedule_stopped"]) == ("off", True)
