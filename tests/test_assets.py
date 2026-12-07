import base64
import hashlib
import io
import tarfile

import pytest

from desk_buddy import assets, config


def tarball(files):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for name, data in files.items():
            info = tarfile.TarInfo(f"package/{name}")
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return buf.getvalue()


@pytest.fixture
def fake_release(tmp_path, monkeypatch):
    """Fake package and models with test-pinned hashes."""
    monkeypatch.setattr(config, "HOME", tmp_path)
    pkg = tarball({name: name.encode() for name in assets.TASKS_VISION_FILES})
    models = {name: name.encode() * 3 for name in assets.MODELS}
    monkeypatch.setattr(assets, "TASKS_VISION_SHA512", base64.b64encode(hashlib.sha512(pkg).digest()).decode())
    monkeypatch.setattr(assets, "MODELS", {
        name: (f"https://example.test/{name}", hashlib.sha256(data).hexdigest()) for name, data in models.items()
    })
    served = {assets.TASKS_VISION_URL: pkg, **{f"https://example.test/{n}": d for n, d in models.items()}}
    calls = []

    def fetch(url):
        calls.append(url)
        return served[url]

    return tmp_path, fetch, calls, served


def test_downloads_once_and_extracts_only_needed_files(fake_release):
    home, fetch, calls, _ = fake_release
    root = assets.ensure_assets(fetch, log=None)
    tv = root / "tasks-vision" / assets.TASKS_VISION_VERSION
    assert sorted(p.relative_to(tv).as_posix() for p in tv.rglob("*") if p.is_file()) == sorted(assets.TASKS_VISION_FILES)
    assert len(calls) == 3
    assets.ensure_assets(fetch, log=None)
    assert len(calls) == 3  # nothing downloaded the second time


def test_rejects_a_tampered_package(fake_release):
    _, fetch, _, served = fake_release
    served[assets.TASKS_VISION_URL] = tarball({"vision_bundle.mjs": b"evil"})
    with pytest.raises(assets.AssetError, match="pinned hash"):
        assets.ensure_assets(fetch, log=None)


def test_replaces_a_corrupted_model(fake_release):
    home, fetch, calls, _ = fake_release
    root = assets.ensure_assets(fetch, log=None)
    (root / "models" / "pose_landmarker_lite.task").write_bytes(b"corrupt")
    assets.ensure_assets(fetch, log=None)
    assert calls[-1].endswith("pose_landmarker_lite.task")
