from __future__ import annotations

import array
import math
import re
import wave
from pathlib import Path

import pytest

from desk_buddy.server import STATIC

from test_server import app, client, hub  # noqa: F401  (the Flask test client these tests use)

SOUNDS = STATIC / "sounds"
MAX_SOUND_S = 3.0  # reminders interrupt; anything longer starts to feel like an alarm
LOUDNESS_WINDOW_S = 0.4  # loudness is compared on the strike, as in CREDITS.md


def offered_recordings() -> set[str]:
    return set(re.findall(r'"([\w-]+\.wav)"', (STATIC / "alerts.js").read_text()))


def credited_groups() -> dict[str, str]:
    """From the table in sounds/CREDITS.md."""
    rows = re.findall(r"^\| `([\w-]+\.wav)` \| (\w+) \|", (SOUNDS / "CREDITS.md").read_text(), re.MULTILINE)
    return dict(rows)


def rms_db(path: Path) -> float:
    with wave.open(str(path)) as w:
        samples = array.array("h", w.readframes(int(w.getframerate() * LOUDNESS_WINDOW_S)))
    return 20 * math.log10(math.sqrt(sum(s * s for s in samples) / len(samples)) / 32768)


def test_font_is_self_hosted(client):
    response = client.get("/static/fonts/source-serif-4.woff2")
    assert response.status_code == 200
    assert response.data[:4] == b"wOF2"
    assert "fonts/source-serif-4.woff2" in (STATIC / "style.css").read_text()
    assert (STATIC / "fonts" / "OFL.txt").exists()


def test_every_recording_is_offered_credited_and_present():
    on_disk = {p.name for p in SOUNDS.glob("*.wav")}
    assert offered_recordings() == on_disk
    assert set(credited_groups()) == on_disk


@pytest.mark.parametrize("name", sorted(p.name for p in SOUNDS.glob("*.wav")))
def test_recordings_are_short_mono_wav_that_the_server_serves(client, name):
    with wave.open(str(SOUNDS / name)) as w:
        assert (w.getnchannels(), w.getsampwidth()) == (1, 2)
        assert w.getnframes() / w.getframerate() <= MAX_SOUND_S
    response = client.get(f"/static/sounds/{name}")
    assert response.status_code == 200
    assert response.data[:4] == b"RIFF"


def test_gentle_sounds_are_quieter_than_attention_sounds():
    groups = credited_groups()
    gentle = [rms_db(SOUNDS / f) for f, g in groups.items() if g == "Gentle"]
    attention = [rms_db(SOUNDS / f) for f, g in groups.items() if g == "Attention"]
    assert gentle and attention
    assert max(gentle) + 6 < min(attention)
