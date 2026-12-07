import json
import stat

import pytest

from desk_buddy import config


def test_each_folder_keeps_its_own_settings_and_calibration(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    config.save_settings(config.Settings(slouch_delay_s=45), a)
    config.save_calibration({"head_height": 0.75}, a)

    assert config.load_settings(a).slouch_delay_s == 45
    assert config.load_calibration(a) == {"head_height": 0.75}
    assert config.load_settings(b).slouch_delay_s == config.Settings().slouch_delay_s
    assert config.load_calibration(b) is None


def test_server_options_in_older_settings_files_are_ignored(tmp_path):
    (tmp_path / config.SETTINGS_FILE).write_text(json.dumps(
        {"ollama_host": "http://saved:11434", "model": "other", "judge_interval_s": 0, "slouch_delay_s": 45}))
    s = config.load_settings(tmp_path)
    assert s.slouch_delay_s == 45  # other saved settings still load
    assert not hasattr(s, "ollama_host")


@pytest.mark.parametrize("key", ["ollama_host", "model", "judge_interval_s"])
def test_server_options_arent_settings(key):
    with pytest.raises(ValueError):
        config.Settings().update({key: "x"})


def test_secret_key_is_private_and_stays_the_same(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "HOME", tmp_path)
    key = config.load_secret_key()
    assert len(key) == 64
    assert config.load_secret_key() == key
    assert stat.S_IMODE((tmp_path / config.SECRET_FILE).stat().st_mode) == 0o600


def test_research_tools_are_off_without_a_key(monkeypatch):
    monkeypatch.delenv("DESK_BUDDY_RESEARCH_KEY", raising=False)
    assert config.research_key() is None
    monkeypatch.setenv("DESK_BUDDY_RESEARCH_KEY", "")
    assert config.research_key() is None


def test_a_short_research_key_is_refused(monkeypatch):
    monkeypatch.setenv("DESK_BUDDY_RESEARCH_KEY", "short")
    with pytest.raises(ValueError, match="at least 16"):
        config.research_key()
    monkeypatch.setenv("DESK_BUDDY_RESEARCH_KEY", "x" * 16)
    assert config.research_key() == "x" * 16


def test_enrollment_is_kept_per_browser(tmp_path):
    assert config.load_enrollment(tmp_path) == {}
    config.save_enrollment({"participant": "P01"}, tmp_path)
    assert config.load_enrollment(tmp_path) == {"participant": "P01"}
