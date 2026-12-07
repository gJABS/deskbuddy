import pytest

from desk_buddy.posture import (
    L_EAR, L_SHOULDER, L_WRIST, NOSE, R_EAR, R_SHOULDER, R_WRIST,
    Deviation, calibrate, deviation, extract, observe, phone_place,
)

FRAME_W = 640


def person(nose_y=350.0, scale=1.0, tilt_dy=0.0, mirror=False, wrists=None):
    """Facing the camera, shoulders centered at (300, 500); scale > 1 leans in."""
    pts = [(0.0, 0.0, 0.0)] * 33
    sx = -1 if mirror else 1
    nose_y = 500 - (500 - nose_y) * scale
    pts[NOSE] = (300, nose_y, 0.99)
    pts[L_EAR] = (300 + sx * 40 * scale, nose_y - 10 * scale, 0.9)
    pts[R_EAR] = (300 - sx * 40 * scale, nose_y - 10 * scale, 0.9)
    pts[L_SHOULDER] = (300 + sx * 100 * scale, 500 + tilt_dy, 0.99)
    pts[R_SHOULDER] = (300 - sx * 100 * scale, 500 - tilt_dy, 0.99)
    for i, p in (wrists or {}).items():
        pts[i] = (p[0], p[1], 0.9)
    return pts


@pytest.fixture
def cal():
    return calibrate([extract(person(), FRAME_W)])


def test_extract_upright():
    f = extract(person(), FRAME_W)
    assert f.head_height == pytest.approx(150 / 200)
    assert f.shoulder_width == pytest.approx(200 / FRAME_W)
    assert f.shoulder_tilt == pytest.approx(0)


def test_extract_needs_head_and_shoulders():
    pts = person()
    pts[R_SHOULDER] = (200, 500, 0.1)
    assert extract(pts, FRAME_W) is None


def test_mirrored_frame_gives_same_tilt():
    assert extract(person(mirror=True), FRAME_W).shoulder_tilt == pytest.approx(0)
    a = extract(person(tilt_dy=20), FRAME_W).shoulder_tilt
    b = extract(person(tilt_dy=20, mirror=True), FRAME_W).shoulder_tilt
    assert abs(a) == pytest.approx(abs(b))


def test_calibrate_uses_median():
    samples = [extract(person(nose_y=y), FRAME_W) for y in (340, 350, 360, 350, 100)]
    assert calibrate(samples)["head_height"] == pytest.approx(150 / 200)


def test_upright_matches_calibration(cal):
    obs = observe(deviation(extract(person(), FRAME_W), cal))
    assert (obs.head, obs.lean, obs.tilted, obs.looking_down) == (0, 0, False, False)
    assert obs.rule_posture() == "upright"


@pytest.mark.parametrize("nose_y,level", [(350, 0), (365, 1), (380, 2), (410, 3)])
def test_head_drop_levels(cal, nose_y, level):
    assert observe(deviation(extract(person(nose_y=nose_y), FRAME_W), cal)).head == level


def test_leaning_in(cal):
    obs = observe(deviation(extract(person(scale=1.25), FRAME_W), cal))
    assert obs.lean == 2
    assert obs.rule_posture() == "leaning_in"


def test_tilted(cal):
    obs = observe(deviation(extract(person(tilt_dy=20), FRAME_W), cal))
    assert obs.tilted
    assert obs.rule_posture() == "tilted"


def test_sensitivity_scales_thresholds():
    d = Deviation(head_drop=0.09, lean=0, tilt=0, look_down=0)
    assert observe(d, "low").head == 0
    assert observe(d, "medium").head == 1
    assert observe(d, "high").head == 1
    assert observe(Deviation(0.11, 0, 0, 0), "high").head == 2


def test_texts_describe_observation(cal):
    obs = observe(deviation(extract(person(nose_y=410), FRAME_W), cal))
    assert "sunk far down" in obs.posture_text()
    assert obs.phone_text(None).endswith("No phone is visible.")
    assert "in the person's hands" in obs.phone_text("hands")


def test_phone_place():
    pts = person()
    assert phone_place((280, 300, 40, 70), pts) == "face"  # above the shoulders, centered
    assert phone_place((280, 560, 40, 70), pts) == "hands"  # below the shoulders, wrists unseen
    near = person(wrists={L_WRIST: (310, 600)})
    assert phone_place((280, 560, 40, 70), near) == "hands"
    far = person(wrists={L_WRIST: (380, 640), R_WRIST: (220, 640)})
    assert phone_place((560, 560, 40, 70), far) == "desk"


def test_phone_place_counts_the_hand_the_phone_hides():
    # free hand visible and far; holding hand barely visible
    pts = person(wrists={L_WRIST: (520, 640)})
    pts[R_WRIST] = (300, 640, 0.3)
    assert phone_place((280, 560, 40, 70), pts) == "hands"


def test_phone_place_measures_to_the_box_edge():
    # a close phone: big box, hand at its edge
    pts = person(wrists={L_WRIST: (430, 700)})
    assert phone_place((180, 520, 240, 200), pts) == "hands"
