"""Install and verify the pinned local inference runtime and models on first launch."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import sys

from scripts.install_llama_runtime import install as install_llama_runtime
from scripts.download_models import install_models


def emit(phase: str, message: str, **details: object) -> None:
    print(json.dumps({
        "type": "setup_progress",
        "phase": phase,
        "message": message,
        **details,
    }), flush=True)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def atomic_json(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".new")
    temporary.write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)


def setup(resources: Path, data_root: Path) -> dict:
    if os.name != "nt":
        raise RuntimeError("The packaged first-run setup currently supports Windows only.")
    resources = resources.resolve()
    data_root = data_root.resolve()
    lock_path = resources / "runtime" / "lock.json"
    manifest_path = resources / "models" / "manifest.json"
    if not lock_path.is_file() or not manifest_path.is_file():
        raise RuntimeError("The packaged runtime lock or model manifest is missing.")

    runtime_dir = data_root / "runtime"
    cache_dir = data_root / "cache" / "downloads"
    emit("runtime_prepare", "Preparing the local inference runtime.")
    install_llama_runtime(
        lock_path,
        runtime_dir,
        cache_dir / "llama",
        progress=lambda item: emit(
            item.get("phase", "runtime_download"),
            "Downloading inference runtime components.",
            **{key: value for key, value in item.items() if key != "phase"},
        ),
    )

    emit("model_prepare", "Preparing the local AI models.")
    installed = install_models(
        lock_path,
        manifest_path,
        data_root,
        progress=False,
        progress_callback=lambda item: emit(
            item.get("phase", "model_download"),
            "Downloading AI models.",
            **{key: value for key, value in item.items() if key != "phase"},
        ),
    )

    required = [
        runtime_dir / "cuda" / "llama-server.exe",
        runtime_dir / "cpu" / "llama-server.exe",
        *(installed),
    ]
    missing = [str(path) for path in required if not path.is_file()]
    if missing:
        raise RuntimeError("Setup verification failed; missing files: " + ", ".join(missing))

    marker = {
        "schemaVersion": 1,
        "status": "ready",
        "python": "3.14.11",
        "runtime": "llama.cpp-b13101",
        "lockSha256": sha256_file(lock_path),
        "manifestSha256": sha256_file(manifest_path),
        "models": [path.relative_to(data_root).as_posix() for path in installed],
    }
    atomic_json(data_root / "setup.json", marker)
    emit("complete", "All components downloaded and verified.")
    return marker


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--resources", type=Path, required=True)
    parser.add_argument("--data-root", type=Path, required=True)
    args = parser.parse_args()
    try:
        setup(args.resources, args.data_root)
    except Exception as exc:
        emit("error", str(exc))
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
