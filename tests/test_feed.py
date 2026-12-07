import pytest

from desk_buddy.app import summarize
from desk_buddy.feed import STALE_S, Feed

from test_posture import person


class Clock:
    def __init__(self):
        self.t = 100.0

    def __call__(self):
        return self.t


def test_connected_goes_stale():
    clock = Clock()
    feed = Feed(clock)
    assert not feed.connected()
    feed.add(person(), 640)
    assert feed.connected()
    clock.t += STALE_S + 0.1
    assert not feed.connected()


def test_recent_window():
    clock = Clock()
    feed = Feed(clock)
    for _ in range(5):
        feed.add(person(), 640)
        clock.t += 0.5
    assert len(feed.recent(1.0)) == 2


def test_phone_place_from_box():
    feed = Feed()
    assert feed.add(person(), 640, (280, 300, 40, 70)).phone == "face"
    assert feed.add(None, 640, (280, 300, 40, 70)).phone is None  # nobody in frame


def test_summarize_smooths_a_window():
    feed = Feed()
    for y in (350, 350, 352, 348):
        feed.add(person(nose_y=y), 640)
    feed.add(None, 640)
    present, features, phone = summarize(feed.recent(5))
    assert present and phone is None
    assert features.head_height == pytest.approx(0.75)


def test_summarize_needs_most_frames_present():
    feed = Feed()
    feed.add(person(), 640)
    for _ in range(3):
        feed.add(None, 640)
    present, features, _ = summarize(feed.recent(5))
    assert not present and features is None


def test_summarize_ignores_a_single_phone_glimpse():
    feed = Feed()
    feed.add(person(), 640, (280, 560, 40, 70))
    for _ in range(7):
        feed.add(person(), 640)
    assert summarize(feed.recent(5))[2] is None
    for _ in range(3):
        feed.add(person(), 640, (280, 560, 40, 70))
    assert summarize(feed.recent(5))[2] == "hands"
