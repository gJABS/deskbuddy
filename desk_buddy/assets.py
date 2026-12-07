"""MediaPipe runtime and models, served locally (never from a CDN) and pinned by hash."""

from __future__ import annotations

import base64
import hashlib
import io
import tarfile
import urllib.request
from collections.abc import Callable
from pathlib import Path

from . import config

TASKS_VISION_VERSION = "1.0.1"
TASKS_VISION_URL = (
    f"https://registry.npmjs.org/@mediapipe/tasks-vision/-/tasks-vision-{TASKS_VISION_VERSION}.tgz"
)
TASKS_VISION_SHA512 = "rvRE2FmAZ6ZxKSw7wq+e+jQDpN3t1B/tD2mJz9SmAzb1msoDkd4dMoE4wAh8Z30Um0PQwLiHr9QtomhmXk3aUQ=="
# what FilesetResolver.forVisionTasks loads: SIMD build + no-SIMD fallback
TASKS_VISION_FILES = (
    "vision_bundle.mjs",
    "wasm/vision_wasm_internal.js",
    "wasm/vision_wasm_internal.wasm",
    "wasm/vision_wasm_nosimd_internal.js",
    "wasm/vision_wasm_nosimd_internal.wasm",
)

MODELS = {
    "pose_landmarker_lite.task": (
        "https://storage.googleapis.com/mediapipe-models/pose_landmarker/pose_landmarker_lite/float16/1/"
        "pose_landmarker_lite.task",
        "59929e1d1ee95287735ddd833b19cf4ac46d29bc7afddbbf6753c459690d574a",
    ),
    # float16, not int8: on GPU, int8 returns the same box for every frame
    "efficientdet_lite0_float16.tflite": (
        "https://storage.googleapis.com/mediapipe-models/object_detector/efficientdet_lite0/float16/1/"
        "efficientdet_lite0.tflite",
        "4b59100025bea1235a84c1038879a6cccc9f6c49f5e41144e91e74d99e780993",
    ),
}

Fetch = Callable[[str], bytes]


class AssetError(RuntimeError):
    pass


def web_dir() -> Path:
    return config.HOME / "web"


def _fetch(url: str) -> bytes:
    with urllib.request.urlopen(url, timeout=120) as r:
        return r.read()


def _write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".part")
    tmp.write_bytes(data)
    tmp.replace(path)


def _sha256_ok(path: Path, expected: str) -> bool:
    return path.exists() and hashlib.sha256(path.read_bytes()).hexdigest() == expected


def ensure_assets(fetch: Fetch = _fetch, log: Callable[[str], None] | None = print) -> Path:
    root = web_dir()
    tv = root / "tasks-vision" / TASKS_VISION_VERSION
    if not all((tv / f).exists() for f in TASKS_VISION_FILES):
        if log:
            log(f"Downloading MediaPipe for the browser ({TASKS_VISION_VERSION}, about 11 MB)...")
        data = fetch(TASKS_VISION_URL)
        digest = base64.b64encode(hashlib.sha512(data).digest()).decode()
        if digest != TASKS_VISION_SHA512:
            raise AssetError("The MediaPipe package didn't match its pinned hash, so it wasn't installed.")
        with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as tar:
            for name in TASKS_VISION_FILES:
                member = tar.extractfile(f"package/{name}")
                if member is None:
                    raise AssetError(f"package/{name} is missing from the MediaPipe package.")
                _write(tv / name, member.read())

    for name, (url, sha256) in MODELS.items():
        path = root / "models" / name
        if not _sha256_ok(path, sha256):
            if log:
                log(f"Downloading {name}...")
            data = fetch(url)
            if hashlib.sha256(data).hexdigest() != sha256:
                raise AssetError(f"{name} didn't match its pinned hash, so it wasn't installed.")
            _write(path, data)
    return root


def asset_paths() -> dict[str, str]:
    return {
        "bundle": f"/vendor/tasks-vision/{TASKS_VISION_VERSION}/vision_bundle.mjs",
        "wasm": f"/vendor/tasks-vision/{TASKS_VISION_VERSION}/wasm",
        "pose": "/vendor/models/pose_landmarker_lite.task",
        "objects": "/vendor/models/efficientdet_lite0_float16.tflite",
    }
