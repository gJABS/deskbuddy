"""python -m desk_buddy.build_answers: rebuilds laya_answers.json only if two runs agree."""

from __future__ import annotations

import json
import sys
import urllib.request

from . import config
from .judge import ANSWERS_FILE, PHONE_QUESTION, POSTURE_QUESTION, Laya, LayaError, fingerprint
from .posture import phone_states, posture_states

REPEAT_TOLERANCE = 1e-6


def _same(a: float, b: float) -> bool:
    return abs(a - b) < REPEAT_TOLERANCE


def _posture_answer(laya: Laya, state: str) -> dict:
    first, second = (laya.ask(state, {"posture": POSTURE_QUESTION})["posture"] for _ in range(2))
    probs = first["probabilities"]
    if first["choice"] != second["choice"] or not all(_same(probs[k], second["probabilities"][k]) for k in probs):
        raise LayaError(f"answers differ between runs for: {state}")
    return {"choice": first["choice"], "probabilities": probs}


def _phone_answer(laya: Laya, state: str) -> float:
    first, second = (laya.ask(state, {"phone": PHONE_QUESTION})["phone"]["noul"] for _ in range(2))
    if not _same(first, second):
        raise LayaError(f"answers differ between runs for: {state}")
    return first


def _read(host: str, path: str) -> dict:
    with urllib.request.urlopen(host + path, timeout=5) as r:
        return json.loads(r.read())


def build(laya: Laya) -> dict:
    model = laya.model if ":" in laya.model else laya.model + ":latest"
    digests = {m["name"]: m["digest"] for m in _read(laya.host, "/api/tags")["models"]}
    return {
        "fingerprint": fingerprint(),
        "model": model,
        "model_digest": digests[model][:12],
        "ollama_version": _read(laya.host, "/api/version")["version"],
        "posture": {state: _posture_answer(laya, state) for state in posture_states()},
        "phone": {state: _phone_answer(laya, state) for state in phone_states()},
    }


def main() -> None:
    # loading the model can outlast the app's 2 s timeout
    laya = Laya(config.OLLAMA_HOST, config.MODEL, timeout=120, answers={})
    status = laya.check()
    if not status["ok"]:
        sys.exit(f"Can't rebuild the answers: {status['message']}")
    try:
        answers = build(laya)
    except LayaError as e:
        sys.exit(f"Can't rebuild the answers: {e}")
    ANSWERS_FILE.write_text(json.dumps(answers, indent=2) + "\n")
    print(f"Wrote {len(answers['posture'])} posture and {len(answers['phone'])} phone answers "
          f"from {answers['model']} ({answers['model_digest']}) to {ANSWERS_FILE}")


if __name__ == "__main__":
    main()
