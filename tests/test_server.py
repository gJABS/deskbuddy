import subprocess
import time

import pytest
from flask import Flask
from flask.sessions import SecureCookieSessionInterface

from desk_buddy import app as app_module
from desk_buddy import config
from desk_buddy.hub import Hub
from desk_buddy.judge import Laya
from desk_buddy.server import create_app

from test_posture import person

COOKIE = "desk_buddy"


def make_hub(**kw):
    hub = Hub(Laya("http://127.0.0.1:9"), **kw)
    hub.laya.check()
    return hub


@pytest.fixture
def hub(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "HOME", tmp_path)
    hub = make_hub()
    yield hub
    hub.stop()


@pytest.fixture
def app(hub):
    return create_app(hub)


@pytest.fixture
def client(app):
    return app.test_client()


def session_id(client):
    with client.session_transaction() as s:
        return s["id"]


@pytest.fixture
def buddy(hub, client):
    client.get("/api/status")
    return hub.get(session_id(client))


def reading(**kw):
    return {"points": [list(p) for p in person(**kw)], "width": 640, "phone": None}


def calibrate(client, buddy, monkeypatch):
    monkeypatch.setattr(app_module, "SETTLE_S", 0.1)
    monkeypatch.setattr(app_module, "CALIBRATION_S", 0.4)
    client.post("/api/reading", json=reading())
    assert client.post("/api/calibrate").status_code == 200
    deadline = time.monotonic() + 3
    while buddy.calibration["active"] and time.monotonic() < deadline:
        client.post("/api/reading", json=reading())
        time.sleep(0.02)
    assert buddy.status()["calibrated"] is True, buddy.calibration


def test_status(client):
    st = client.get("/api/status").get_json()
    assert st["status"] == "uncalibrated"
    assert st["calibrated"] is False
    assert st["feed"]["connected"] is False
    assert st["laya"]["ok"] is False


def test_reading_is_validated(client):
    assert client.post("/api/reading", json=reading()).status_code == 204
    assert client.post("/api/reading", json={"points": None, "width": 640}).status_code == 204
    assert client.post("/api/reading", json={"points": [[1, 2, 3]], "width": 640}).status_code == 400
    assert client.post("/api/reading", json={**reading(), "width": 0}).status_code == 400
    assert client.post("/api/reading", json={**reading(), "phone": [1, 2]}).status_code == 400
    bad = reading()
    bad["points"][0] = ["x", 1, 1]
    assert client.post("/api/reading", json=bad).status_code == 400
    assert client.post("/api/reading", data="nope").status_code == 400


def test_readings_connect_the_feed(client):
    client.post("/api/reading", json=reading())
    assert client.get("/api/status").get_json()["feed"]["connected"] is True


def test_no_feed_status(buddy):
    buddy.monitor.set_calibration({"head_height": 0.75, "shoulder_width": 0.3125, "shoulder_tilt": 0.0,
                                   "head_pitch": 0.125})
    buddy.tick()
    assert buddy.status()["status"] == "no_feed"


def test_calibrate_then_judge_from_readings(buddy, client, monkeypatch):
    monkeypatch.setattr(app_module, "SETTLE_S", 0.1)
    monkeypatch.setattr(app_module, "CALIBRATION_S", 0.4)
    assert client.post("/api/calibrate").status_code == 409  # no camera readings yet

    client.post("/api/reading", json=reading())
    assert client.post("/api/calibrate").status_code == 200
    deadline = time.monotonic() + 3
    while buddy.calibration["active"] and time.monotonic() < deadline:
        client.post("/api/reading", json=reading())
        time.sleep(0.02)
    st = client.get("/api/status").get_json()
    assert st["calibrated"] is True, st["calibration"]
    assert st["reference"]["head_height"] == pytest.approx(0.75)

    # slumped; Ollama is unreachable here, so stored answers decide
    monkeypatch.setattr(app_module, "WINDOW_S", 0.2)
    time.sleep(0.25)  # let the upright calibration readings leave the smoothing window
    for _ in range(10):
        client.post("/api/reading", json=reading(nose_y=410))
    buddy.tick()
    st = client.get("/api/status").get_json()
    assert st["status"] == "slouching"
    assert st["judgment"]["source"] == "stored"
    assert st["judgment"]["posture_probs"]["slouching"] > 0
    assert st["laya"]["source"] == "stored"
    assert "error" not in st["judgment"]  # error text can name the Ollama server


def test_calibration_fails_without_a_clear_view(buddy, client, monkeypatch):
    monkeypatch.setattr(app_module, "SETTLE_S", 0.05)
    monkeypatch.setattr(app_module, "CALIBRATION_S", 0.2)
    client.post("/api/reading", json={"points": None, "width": 640})
    client.post("/api/calibrate")
    deadline = time.monotonic() + 3
    while buddy.calibration["active"] and time.monotonic() < deadline:
        client.post("/api/reading", json={"points": None, "width": 640})
        time.sleep(0.02)
    assert "Couldn't see your head" in buddy.calibration["error"]


def test_settings_are_validated_and_saved(client, buddy, tmp_path):
    r = client.post("/api/settings", json={"slouch_delay_s": "45", "sensitivity": "high", "detect_phone": False})
    assert r.status_code == 200
    s = r.get_json()["settings"]
    assert (s["slouch_delay_s"], s["sensitivity"], s["detect_phone"]) == (45.0, "high", False)
    saved = tmp_path / "users" / session_id(client) / "settings.json"
    assert '"slouch_delay_s": 45.0' in saved.read_text()

    assert client.post("/api/settings", json={"sensitivity": "extreme"}).status_code == 400
    assert client.post("/api/settings", json={"nope": 1}).status_code == 400
    assert client.post("/api/settings", json={"slouch_delay_s": -5}).status_code == 400


def test_pause_and_resume(client):
    client.post("/api/pause")
    assert client.get("/api/status").get_json()["paused"] is True
    client.post("/api/resume")
    assert client.get("/api/status").get_json()["paused"] is False


def test_test_alert_is_recorded_for_the_page_to_deliver(client, monkeypatch):
    def fail(*a, **kw):
        raise AssertionError("the server shouldn't try to notify or play sounds itself")

    monkeypatch.setattr(subprocess, "Popen", fail)
    client.post("/api/test-alert")
    alerts = client.get("/api/status").get_json()["alerts"]
    assert alerts[0]["kind"] == "test"


def test_page_and_config(client):
    assert b"Desk Buddy" in client.get("/").data
    cfg = client.get("/api/config").get_json()
    assert cfg["assets"]["bundle"].endswith("vision_bundle.mjs")


def test_vendor_serves_only_downloaded_files(client, tmp_path):
    (tmp_path / "web" / "models").mkdir(parents=True)
    (tmp_path / "web" / "models" / "a.wasm").write_bytes(b"\0asm")
    r = client.get("/vendor/models/a.wasm")
    assert r.status_code == 200 and r.mimetype == "application/wasm"
    assert client.get("/vendor/models/missing.task").status_code == 404
    assert client.get("/vendor/../settings.json").status_code == 404
    assert client.get("/vendor/../secret_key").status_code == 404


def test_two_browsers_share_nothing(app, hub, monkeypatch):
    a, b = app.test_client(), app.test_client()
    a.get("/api/status")
    b.get("/api/status")
    assert session_id(a) != session_id(b)
    me = hub.get(session_id(a))

    calibrate(a, me, monkeypatch)
    a.post("/api/pause")
    a.post("/api/test-alert")
    assert a.post("/api/settings", json={"slouch_delay_s": 45}).status_code == 200
    me.monitor.monitored_s = 60.0

    mine, theirs = a.get("/api/status").get_json(), b.get("/api/status").get_json()
    assert (mine["feed"]["connected"], mine["calibrated"], mine["paused"]) == (True, True, True)
    assert (theirs["feed"]["connected"], theirs["calibrated"], theirs["paused"]) == (False, False, False)
    assert (mine["settings"]["slouch_delay_s"], theirs["settings"]["slouch_delay_s"]) == (45.0, 20.0)
    assert (len(mine["alerts"]), theirs["alerts"]) == (1, [])
    assert (mine["stats"]["monitored_s"], theirs["stats"]["monitored_s"]) == (60.0, 0.0)


def test_calibration_and_settings_come_back_after_a_restart(app, hub, client, buddy, monkeypatch):
    calibrate(client, buddy, monkeypatch)
    client.post("/api/settings", json={"sensitivity": "high"})
    cookie = client.get_cookie(COOKIE).value

    restarted = make_hub()
    try:
        returning = create_app(restarted).test_client()
        returning.set_cookie(COOKIE, cookie)
        st = returning.get("/api/status").get_json()
        assert session_id(returning) == session_id(client)
        assert st["calibrated"] is True
        assert st["settings"]["sensitivity"] == "high"
        assert st["stats"]["monitored_s"] == 0.0  # stats are for this session only
    finally:
        restarted.stop()


def test_forged_cookie_gets_a_new_session(client, tmp_path):
    other = Flask("forger")
    other.secret_key = "not the server's key"
    forged = SecureCookieSessionInterface().get_signing_serializer(other).dumps({"id": "../../evil"})
    client.set_cookie(COOKIE, forged)

    assert client.post("/api/settings", json={"sensitivity": "high"}).status_code == 200
    assert session_id(client) != "../../evil"
    assert not list(tmp_path.rglob("evil"))
    assert [p.name for p in (tmp_path / "users").iterdir()] == [session_id(client)]


def test_cookie_is_private_and_sent_only_once(client):
    header = client.get("/api/status").headers["Set-Cookie"]
    assert "HttpOnly" in header and "SameSite=Lax" in header and "Expires=" in header
    assert "Secure" not in header
    assert "Set-Cookie" not in client.get("/api/status").headers


def test_cookie_is_secure_when_configured(hub, monkeypatch):
    monkeypatch.setenv("DESK_BUDDY_SECURE_COOKIES", "1")
    client = create_app(hub).test_client()
    assert "Secure" in client.get("/api/status").headers["Set-Cookie"]


@pytest.mark.parametrize("change", [
    {"ollama_host": "http://169.254.169.254/"}, {"model": "other"}, {"judge_interval_s": 0},
])
def test_visitors_cant_change_server_options(client, hub, change):
    assert client.post("/api/settings", json=change).status_code == 400
    assert hub.laya.host == "http://127.0.0.1:9" and hub.laya.model == "laya"
    assert not set(change) & set(client.get("/api/status").get_json()["settings"])


def test_oversized_requests_are_refused(client):
    assert client.post("/api/settings", json={"sound_name": "x" * 70_000}).status_code == 413


def test_full_server_answers_503_with_a_message(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "HOME", tmp_path)
    hub = make_hub(max_users=1)
    try:
        app = create_app(hub)
        first, second = app.test_client(), app.test_client()
        first.post("/api/reading", json=reading())
        r = second.get("/api/status")
        assert r.status_code == 503
        assert "full" in r.get_json()["error"]
    finally:
        hub.stop()
