import pytest

from desk_buddy import config
from desk_buddy.hub import IDLE_S, Busy, Hub
from desk_buddy.judge import Laya

from test_posture import person


class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def make(tmp_path, monkeypatch, clock):
    monkeypatch.setattr(config, "HOME", tmp_path)
    hubs = []

    def _make(max_users=20):
        hub = Hub(Laya("http://127.0.0.1:9"), max_users=max_users, clock=clock)
        hubs.append(hub)
        return hub

    yield _make
    for hub in hubs:
        hub.stop()


def stream(buddy):
    buddy.add_reading(person(), 640)


def test_same_id_gets_the_same_buddy(make):
    hub = make()
    assert hub.get("a") is hub.get("a")
    assert hub.get("a") is not hub.get("b")


def test_each_user_has_their_own_folder_and_shares_laya(make, tmp_path):
    hub = make()
    a, b = hub.get("a"), hub.get("b")
    assert (a.home, b.home) == (tmp_path / "users" / "a", tmp_path / "users" / "b")
    assert a.laya is b.laya is hub.laya


def test_laya_uses_the_server_level_options(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "OLLAMA_HOST", "http://from-env:11434")
    monkeypatch.setattr(config, "MODEL", "other")
    laya = Hub().laya
    assert (laya.host, laya.model) == ("http://from-env:11434", "other")


def test_idle_sessions_are_dropped_and_stopped(make, clock):
    hub = make()
    idle, active = hub.get("idle"), hub.get("active")
    assert idle._running.is_set()

    clock.now = IDLE_S
    hub.get("active")
    clock.now = IDLE_S + 1
    hub.get("new")

    assert not idle._running.is_set()
    assert hub.get("active") is active
    assert hub.get("idle") is not idle


def test_a_dropped_user_gets_their_calibration_back(make, clock):
    hub = make()
    a = hub.get("a")
    config.save_calibration({"head_height": 0.75, "shoulder_width": 0.3, "shoulder_tilt": 0.0, "head_pitch": 0.2}, a.home)

    clock.now = IDLE_S + 1
    hub.get("b")
    assert hub.get("a").monitor.calibration["head_height"] == 0.75


def test_at_the_cap_the_oldest_session_without_a_camera_makes_room(make, clock):
    hub = make(max_users=3)
    camera, older, newer = hub.get("camera"), hub.get("older"), hub.get("newer")
    stream(camera)
    clock.now = 1.0
    hub.get("newer")

    hub.get("arrival")

    assert not older._running.is_set()
    assert camera._running.is_set() and newer._running.is_set()


def test_busy_when_everyone_has_a_camera_running(make):
    hub = make(max_users=2)
    a, b = hub.get("a"), hub.get("b")
    stream(a)
    stream(b)

    with pytest.raises(Busy):
        hub.get("c")
    assert a._running.is_set() and b._running.is_set()
    assert hub.get("a") is a  # people already in aren't affected


def test_stop_ends_every_session(make):
    hub = make()
    a, b = hub.get("a"), hub.get("b")
    hub.stop()
    assert not a._running.is_set() and not b._running.is_set()
