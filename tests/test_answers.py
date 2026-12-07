import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from desk_buddy.judge import (
    ANSWERS_FILE, POSTURE_QUESTION, RETRY_AFTER_S, Laya, fingerprint, load_answers,
)
from desk_buddy.posture import Observation, phone_states, posture_states

UNREACHABLE = "http://127.0.0.1:9"
REBUILD = "Stale answers. With Ollama running, run: python -m desk_buddy.build_answers"
SLIGHT_SLOUCH = Observation(head=1, lean=0, tilted=False, looking_down=False)
LIVE_REPLY = {"answers": {
    "posture": {"choice": "tilted", "probabilities": {"tilted": 0.9, "upright": 0.1}},
    "phone": {"noul": 0.1},
}}
TAGS_REPLY = {"models": [{"name": "laya:latest"}]}


class Clock:
    now = 1000.0

    def __call__(self):
        return self.now


class Handler(BaseHTTPRequestHandler):
    def _reply(self):
        self.rfile.read(int(self.headers.get("Content-Length", 0)))
        self.server.hits += 1
        body = self.server.replies.get(self.path, self.server.body)
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    do_GET = do_POST = _reply

    def log_message(self, *args):
        pass


@pytest.fixture
def stub():
    """Answers 200 with whatever the test sets, as a proxy could."""
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.hits, server.body, server.replies = 0, b"", {}
    server.url = f"http://127.0.0.1:{server.server_address[1]}"
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server
    server.shutdown()
    server.server_close()


def healthy(stub):
    stub.body = json.dumps(LIVE_REPLY).encode()
    stub.replies = {"/api/tags": json.dumps(TAGS_REPLY).encode()}


def test_answers_cover_exactly_the_sentences_desk_buddy_can_send():
    answers = json.loads(ANSWERS_FILE.read_text())
    assert (len(posture_states()), len(phone_states())) == (24, 8)
    assert set(answers["posture"]) == set(posture_states()), REBUILD
    assert set(answers["phone"]) == set(phone_states()), REBUILD


def test_answers_are_for_the_current_questions():
    assert json.loads(ANSWERS_FILE.read_text())["fingerprint"] == fingerprint(), REBUILD
    assert load_answers(), REBUILD


def test_each_stored_answer_is_a_valid_decision():
    answers = load_answers()
    for answer in answers["posture"].values():
        assert set(answer["probabilities"]) == set(POSTURE_QUESTION["criteria"])
        assert answer["choice"] == max(answer["probabilities"], key=answer["probabilities"].get)
    assert all(0 <= p <= 1 for p in answers["phone"].values())


def test_stored_answers_decide_when_ollama_is_unreachable():
    j = Laya(UNREACHABLE).judge(SLIGHT_SLOUCH, "hands")
    # the rule says upright, so this came from the stored answers
    assert SLIGHT_SLOUCH.rule_posture() == "upright"
    assert (j.source, j.posture, j.phone) == ("stored", "slouching", True)
    assert j.posture_probs["slouching"] == pytest.approx(0.39, abs=0.01)
    assert j.phone_prob > 0.5


def test_stored_answers_without_phone_detection():
    j = Laya(UNREACHABLE).judge(SLIGHT_SLOUCH, "hands", check_phone=False)
    assert (j.source, j.phone, j.phone_prob, j.phone_text) == ("stored", False, None, "")


def test_rule_decides_without_stored_answers():
    j = Laya(UNREACHABLE, answers={}).judge(SLIGHT_SLOUCH, "hands")
    assert (j.source, j.posture, j.phone) == ("rule", "upright", True)


def test_rule_decides_for_a_sentence_with_no_stored_answer():
    answers = {"posture": {}, "phone": load_answers()["phone"]}
    assert Laya(UNREACHABLE, answers=answers).judge(SLIGHT_SLOUCH, None).source == "rule"


@pytest.mark.parametrize("content", [None, "not json", "[]", '{"posture": {}}', '{"fingerprint": "older"}'])
def test_unusable_answer_files_are_ignored(tmp_path, content):
    path = tmp_path / "answers.json"
    if content is not None:
        path.write_text(content)
    assert load_answers(path) == {}


@pytest.mark.parametrize("given,kept", [
    ("https://ollama.example.com", "https://ollama.example.com"),
    ("https://ollama.example.com/", "https://ollama.example.com"),
    ("https://example.com/ollama/", "https://example.com/ollama"),
    ("gpu-box:11434", "http://gpu-box:11434"),
])
def test_host_forms(given, kept):
    assert Laya(given).host == kept


@pytest.mark.parametrize("body", [
    b"<html>Please log in</html>", b"[]", b"{}", b'{"answers": []}', b'{"answers": {"posture": {}}}',
    b'{"answers": {"posture": {"choice": "upright", "probabilities": {}}, "phone": {"noul": "high"}}}',
])
def test_replies_that_arent_from_ollama_fall_back(stub, body):
    stub.body = body
    laya = Laya(stub.url)
    assert laya.check()["ok"] is False
    assert laya.judge(SLIGHT_SLOUCH, "hands").source == "stored"


def test_credentials_in_the_url_fall_back_instead_of_crashing():
    laya = Laya("http://user:secret@ollama.invalid")
    assert laya.check()["ok"] is False
    j = laya.judge(SLIGHT_SLOUCH, "hands")
    assert j.source == "stored"


def test_visitors_cant_learn_the_server_from_the_status(stub):
    host = "http://user:secret@ollama.invalid"
    for laya in (Laya(host), Laya(stub.url)):
        healthy(stub)
        checks = [laya.status, laya.check()]
        stub.body = b"<html>down</html>"
        laya._retry_at = 0
        laya.judge(SLIGHT_SLOUCH, None)
        checks.append(laya.status)
        for status in checks:
            assert laya.host not in status["message"] and "secret" not in status["message"]


def test_a_failure_pauses_live_calls_until_the_retry_time(stub):
    healthy(stub)
    clock = Clock()
    laya = Laya(stub.url, clock=clock)
    assert laya.judge(SLIGHT_SLOUCH, None).source == "laya"

    stub.body = b"<html>down</html>"
    assert laya.judge(SLIGHT_SLOUCH, None).source == "stored"

    hits = stub.hits
    clock.now += RETRY_AFTER_S - 1
    j = laya.judge(SLIGHT_SLOUCH, None)
    assert j.source == "stored" and j.error
    assert stub.hits == hits

    healthy(stub)
    clock.now += 1
    assert laya.judge(SLIGHT_SLOUCH, None).source == "laya"


def test_a_passing_check_ends_the_pause(stub):
    stub.body = b"<html>down</html>"
    laya = Laya(stub.url, clock=Clock())
    assert laya.judge(SLIGHT_SLOUCH, None).source == "stored"

    healthy(stub)
    assert laya.judge(SLIGHT_SLOUCH, None).source == "stored"
    assert laya.check()["ok"] is True
    assert laya.judge(SLIGHT_SLOUCH, None).source == "laya"


def test_a_failing_check_doesnt_pause_live_calls(stub):
    laya = Laya(UNREACHABLE, clock=Clock())
    assert laya.check()["ok"] is False
    assert laya._retry_at == 0


def test_status_follows_what_is_actually_deciding(stub):
    # Ollama comes up after the startup check
    stub.body = b"<html>down</html>"
    clock = Clock()
    laya = Laya(stub.url, clock=clock)
    assert laya.check()["source"] == "stored"
    healthy(stub)
    laya.judge(SLIGHT_SLOUCH, None)
    assert (laya.status["ok"], laya.status["source"]) == (True, "laya")

    # then goes down
    stub.body = b"<html>down</html>"
    laya.judge(SLIGHT_SLOUCH, None)
    assert (laya.status["ok"], laya.status["source"]) == (False, "stored")
    assert "stopped answering" in laya.status["message"]


def test_status_says_rule_without_stored_answers():
    laya = Laya(UNREACHABLE, answers={})
    assert laya.status["source"] == "rule"
    status = laya.check()
    assert status["source"] == "rule" and "fallback rule" in status["message"]


def test_a_missing_model_keeps_its_hint_after_judging(stub):
    stub.replies = {"/api/tags": b'{"models": []}'}
    stub.body = b"<html>not found</html>"
    laya = Laya(stub.url)
    assert "ollama pull" in laya.check()["message"]
    laya.judge(SLIGHT_SLOUCH, None)
    assert "ollama pull" in laya.status["message"]
