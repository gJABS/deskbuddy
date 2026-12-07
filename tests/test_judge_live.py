import json
import urllib.request

import pytest

from desk_buddy.judge import PHONE_QUESTION, POSTURE_QUESTION, Laya, load_answers
from desk_buddy.posture import Observation, phone_states, posture_states

HOST = "http://localhost:11434"


@pytest.fixture(scope="module")
def laya():
    try:
        with urllib.request.urlopen(HOST + "/api/tags", timeout=2) as r:
            names = {m["name"] for m in json.loads(r.read())["models"]}
    except OSError:
        pytest.skip("Ollama isn't running")
    if "laya:latest" not in names:
        pytest.skip("run `ollama pull laya` first")
    return Laya(HOST)


@pytest.mark.parametrize("obs,expected", [
    (Observation(head=0, lean=0, tilted=False, looking_down=False), "upright"),
    (Observation(head=2, lean=0, tilted=False, looking_down=False), "slouching"),
    (Observation(head=3, lean=1, tilted=False, looking_down=False), "slouching"),
    (Observation(head=0, lean=2, tilted=False, looking_down=False), "leaning_in"),
    (Observation(head=0, lean=0, tilted=True, looking_down=False), "tilted"),
])
def test_posture(laya, obs, expected):
    j = laya.judge(obs, None, check_phone=False)
    assert j.source == "laya", j.error
    assert j.posture == expected, j.posture_probs


@pytest.mark.parametrize("phone,looking_down,expected", [
    (None, False, False),
    (None, True, False),
    ("desk", False, False),
    ("hands", False, True),
    ("hands", True, True),
    ("face", False, True),
])
def test_phone(laya, phone, looking_down, expected):
    obs = Observation(head=0, lean=0, tilted=False, looking_down=looking_down)
    j = laya.judge(obs, phone)
    assert j.phone == expected, j.phone_prob


def test_falls_back_to_rule_when_ollama_is_unreachable():
    j = Laya("http://127.0.0.1:9", answers={}).judge(Observation(3, 0, False, False), "hands")
    assert (j.source, j.posture, j.phone) == ("rule", "slouching", True)
    assert "can't reach Ollama" in j.error


def test_stored_answers_match_live_laya(laya):
    stored = load_answers()
    for state in posture_states():
        live = laya.ask(state, {"posture": POSTURE_QUESTION})["posture"]
        assert live["choice"] == stored["posture"][state]["choice"], state
        assert live["probabilities"] == pytest.approx(stored["posture"][state]["probabilities"], abs=1e-4), state
    for state in phone_states():
        live = laya.ask(state, {"phone": PHONE_QUESTION})["phone"]["noul"]
        assert live == pytest.approx(stored["phone"][state], abs=1e-4), state
