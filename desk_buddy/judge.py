"""Asks Laya through Ollama's /v1/systemone endpoint."""

from __future__ import annotations

import hashlib
import http.client
import json
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

from .posture import Observation

# chosen by testing: "the state text" and a choice question beat direct yes/no questions
POSTURE_QUESTION = {
    "type": "choice",
    "instructions": "Which best describes the posture of the person in the state text?",
    "criteria": {
        "upright": "Sitting up straight in their normal position",
        "slouching": "Head sunk down toward the shoulders, slumped or hunched",
        "leaning_in": "Leaning forward toward the screen",
        "tilted": "Leaning or tilting to one side",
    },
}
PHONE_QUESTION = {
    "type": "noul",
    "instructions": "Does the state text mention a phone in the person's hands or near their face?",
    "criteria": {
        "true": "The state text says a phone is in the person's hands or near their face.",
        "false": "The state text says no phone is visible, or the phone is just lying somewhere.",
    },
}
PHONE_THRESHOLD = 0.5

# rebuild with: python -m desk_buddy.build_answers
ANSWERS_FILE = Path(__file__).with_name("laya_answers.json")
# judging holds the session lock, so back off after a failure
RETRY_AFTER_S = 30.0


def fingerprint() -> str:
    """Changes with the questions, so stale answers are ignored."""
    return hashlib.sha256(json.dumps([POSTURE_QUESTION, PHONE_QUESTION], sort_keys=True).encode()).hexdigest()


def load_answers(path: Path = ANSWERS_FILE) -> dict:
    try:
        answers = json.loads(path.read_text())
        return answers if answers["fingerprint"] == fingerprint() else {}
    except (OSError, ValueError, KeyError, TypeError):
        return {}


class LayaError(RuntimeError):
    pass


@dataclass
class Judgment:
    posture: str  # upright, slouching, leaning_in, or tilted
    phone: bool
    source: str  # "laya", "stored", or "rule"
    posture_probs: dict[str, float] = field(default_factory=dict)
    phone_prob: float | None = None
    posture_text: str = ""
    phone_text: str = ""
    latency_ms: float = 0.0
    error: str | None = None

    @property
    def bad_posture(self) -> bool:
        return self.posture != "upright"


class Laya:
    # short: judging runs every second
    def __init__(self, host: str, model: str = "laya", timeout: float = 2.0,
                 answers: dict | None = None, clock=time.monotonic):
        self.host = host.rstrip("/") if host.startswith("http") else "http://" + host.rstrip("/")
        self.model = model
        self.timeout = timeout
        self.answers = load_answers() if answers is None else answers
        self._clock = clock
        self._retry_at = 0.0
        self._last_error: str | None = None
        self.status = {"ok": False, "source": self._fallback(), "message": "Ollama hasn't been checked yet."}

    def _fallback(self) -> str:
        return "stored" if self.answers else "rule"

    def _fallback_text(self) -> str:
        return "Using Laya's stored answers." if self.answers else "Using the fallback rule."

    def check(self) -> dict:
        """The status is public, so it never names the server; only the log does."""
        self.status = self._check()
        if self.status["ok"]:
            self._retry_at = 0.0
        return self.status

    def _check(self) -> dict:
        try:
            with urllib.request.urlopen(self.host + "/api/tags", timeout=3) as r:
                names = {m["name"] for m in json.loads(r.read()).get("models", [])}
        except (OSError, http.client.HTTPException, ValueError, KeyError, TypeError, AttributeError) as e:
            print(f"Can't use Ollama at {self.host}: {e!r}")
            return {"ok": False, "source": self._fallback(),
                    "message": f"Ollama isn't reachable. {self._fallback_text()}"}
        model = self.model if ":" in self.model else self.model + ":latest"
        if model not in names and self.model not in names:
            return {"ok": False, "source": self._fallback(),
                    "message": f"Model {self.model!r} isn't pulled. Run: ollama pull {self.model}. "
                               f"{self._fallback_text()}"}
        return self._connected()

    def _connected(self) -> dict:
        return {"ok": True, "source": "laya", "message": f"Using {self.model} on Ollama."}

    def ask(self, state: str, questions: dict) -> dict:
        body = json.dumps({"model": self.model, "state": state, "questions": questions}).encode()
        req = urllib.request.Request(
            self.host + "/v1/systemone", data=body, headers={"Content-Type": "application/json"}
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                return json.loads(resp.read())["answers"]
        except urllib.error.HTTPError as e:
            detail = e.read().decode(errors="replace")
            try:
                detail = json.loads(detail).get("error", detail)
            except (ValueError, AttributeError):
                pass
            raise LayaError(f"Ollama returned HTTP {e.code}: {detail}") from None
        except (OSError, http.client.HTTPException) as e:
            reason = getattr(e, "reason", e)
            raise LayaError(f"can't reach Ollama: {reason}") from None
        except (ValueError, KeyError, TypeError):
            raise LayaError("the server's reply didn't come from Ollama") from None

    def judge(self, obs: Observation, phone: str | None, check_phone: bool = True) -> Judgment:
        posture_text = obs.posture_text()
        phone_text = obs.phone_text(phone) if check_phone else ""
        if self._clock() < self._retry_at:
            return self._without_ollama(obs, phone, check_phone, posture_text, phone_text)
        start = time.perf_counter()
        try:
            posture = self.ask(posture_text, {"posture": POSTURE_QUESTION})["posture"]
            phone_prob = None
            if check_phone:
                phone_prob = self.ask(phone_text, {"phone": PHONE_QUESTION})["phone"]["noul"]
            judgment = _from_answers(posture, phone_prob, "laya", posture_text, phone_text,
                                     latency_ms=(time.perf_counter() - start) * 1000)
        except (LayaError, KeyError, TypeError) as e:
            self._retry_at = self._clock() + RETRY_AFTER_S
            self._last_error = str(e)
            # keep a failed check's more specific message
            if self.status["ok"]:
                self.status = {"ok": False, "source": self._fallback(),
                               "message": f"Ollama stopped answering. {self._fallback_text()}"}
            return self._without_ollama(obs, phone, check_phone, posture_text, phone_text)
        if not self.status["ok"]:
            self.status = self._connected()
        return judgment

    def _without_ollama(
        self, obs: Observation, phone: str | None, check_phone: bool, posture_text: str, phone_text: str
    ) -> Judgment:
        posture = self.answers.get("posture", {}).get(posture_text)
        phone_prob = self.answers.get("phone", {}).get(phone_text) if check_phone else None
        if posture is not None and (phone_prob is not None or not check_phone):
            return _from_answers(posture, phone_prob, "stored", posture_text, phone_text, error=self._last_error)
        return Judgment(
            posture=obs.rule_posture(),
            phone=check_phone and phone in ("hands", "face"),
            source="rule",
            posture_text=posture_text,
            phone_text=phone_text,
            error=self._last_error,
        )


def _from_answers(posture: dict, phone_prob: float | None, source: str, posture_text: str, phone_text: str,
                  latency_ms: float = 0.0, error: str | None = None) -> Judgment:
    return Judgment(
        posture=posture["choice"],
        phone=phone_prob is not None and phone_prob >= PHONE_THRESHOLD,
        source=source,
        posture_probs=posture["probabilities"],
        phone_prob=phone_prob,
        posture_text=posture_text,
        phone_text=phone_text,
        latency_ms=latency_ms,
        error=error,
    )
