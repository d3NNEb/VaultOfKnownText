"""Stage verified local GGUF models into the Windows installer resources.

The script copies model files from the current user's application data directory.
It never moves or deletes the installed source models.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import shutil
import sys


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.core.paths import get_data_root
from scripts.download_models import load_model_plan

LOCK_PATH = ROOT / "runtime" / "lock.json"
MANIFEST_PATH = ROOT / "models" / "manifest.json"
STAGE_DIR = ROOT / "resources" / "models"
CHUNK_SIZE = 4 * 1024 * 1024


class ModelStagingError(RuntimeError):
    """Raised when a verified model cannot be staged for packaging."""


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(CHUNK_SIZE), b""):
            digest.update(chunk)
    return digest.hexdigest()


def stage_models() -> list[Path]:
    try:
        lock = json.loads(LOCK_PATH.read_text(encoding="utf-8"))
        artifact_by_id = {item["id"]: item["artifact"] for item in lock["models"]}
        plan = load_model_plan(LOCK_PATH, MANIFEST_PATH, get_data_root())
    except (OSError, KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
        raise ModelStagingError(f"Could not load the pinned model plan: {exc}") from exc

    if STAGE_DIR.exists():
        shutil.rmtree(STAGE_DIR)
    STAGE_DIR.mkdir(parents=True)

    staged: list[Path] = []
    for item in plan:
        source: Path = item["target"]
        expected = item["sha256"]
        if not source.is_file():
            raise ModelStagingError(
                f"Required model is not installed: {source}\n"
                "Run 'npm run models:install' first."
            )
        actual = sha256_file(source)
        if actual != expected:
            raise ModelStagingError(
                f"Installed model failed SHA-256 verification: {item['id']} "
                f"(expected {expected}, received {actual})."
            )

        relative = Path(artifact_by_id[item["id"]])
        if relative.is_absolute() or ".." in relative.parts:
            raise ModelStagingError(f"Unsafe model artifact path: {relative}")
        destination = (ROOT / "resources" / relative).resolve()
        if not destination.is_relative_to((ROOT / "resources" / "models").resolve()):
            raise ModelStagingError(f"Model staging path escapes resources/models: {relative}")
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, destination)
        if sha256_file(destination) != expected:
            destination.unlink(missing_ok=True)
            raise ModelStagingError(f"Staged model failed SHA-256 verification: {item['id']}")
        staged.append(destination)
        print(f"Staged verified model: {item['id']} ({destination.stat().st_size:,} bytes)")

    shutil.copyfile(MANIFEST_PATH, STAGE_DIR / "manifest.json")
    print(f"Staged {len(staged)} model files under {STAGE_DIR}.")
    return staged


def main() -> int:
    try:
        stage_models()
    except (ModelStagingError, OSError, ValueError) as exc:
        print(f"Model staging failed: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
