"""Download, verify, and atomically install the pinned local GGUF models.

This is an explicit setup operation. Normal application startup never downloads models.
"""
from __future__ import annotations

import argparse
import hashlib
import http.client
import json
import os
from pathlib import Path, PurePosixPath
import re
import sys
from typing import Callable
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from backend.core.paths import get_data_root
from scripts.install_llama_runtime import build_download_ssl_context


CHUNK_SIZE = 4 * 1024 * 1024
MAX_MODEL_BYTES = 20 * 1024 * 1024 * 1024
SHA256_PATTERN = re.compile(r"^[a-f0-9]{64}$", re.IGNORECASE)
CONTENT_RANGE_PATTERN = re.compile(r"^bytes (\d+)-(\d+)/(\d+|\*)$", re.IGNORECASE)


class ModelDownloadError(RuntimeError):
    """Raised when a pinned model cannot be safely downloaded or installed."""


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(CHUNK_SIZE), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _atomic_write_json(path: Path, value: dict) -> None:
    temporary = path.with_name(path.name + ".new")
    temporary.write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)


def _safe_artifact_path(data_root: Path, relative_value: str) -> Path:
    if not isinstance(relative_value, str) or not relative_value:
        raise ModelDownloadError("Model artifact path must be a non-empty relative path.")
    relative = PurePosixPath(relative_value.replace("\\", "/"))
    if relative.is_absolute() or any(part in {"", ".", ".."} or ":" in part for part in relative.parts):
        raise ModelDownloadError(f"Unsafe model artifact path: {relative_value!r}")
    root = data_root.resolve()
    target = root.joinpath(*relative.parts).resolve()
    if not target.is_relative_to(root):
        raise ModelDownloadError(f"Model artifact path escapes the application data directory: {relative_value!r}")
    return target


def load_model_plan(lock_path: Path, manifest_path: Path, data_root: Path) -> list[dict]:
    try:
        lock = json.loads(lock_path.read_text(encoding="utf-8"))
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        lock_models = lock["models"]
        manifest_models = manifest["models"]
        if not isinstance(lock_models, list) or not isinstance(manifest_models, list):
            raise TypeError("models must be arrays")
        manifest_by_id = {item["id"]: item for item in manifest_models}
    except (OSError, KeyError, TypeError, json.JSONDecodeError) as exc:
        raise ModelDownloadError(f"Could not load model lock/manifest: {exc}") from exc

    if len(manifest_by_id) != len(manifest_models):
        raise ModelDownloadError("Model manifest contains duplicate or invalid model IDs.")

    plan: list[dict] = []
    seen_ids: set[str] = set()
    for item in lock_models:
        try:
            model_id = item["id"]
            role = item["role"]
            filename = item["file"]
            url = item["url"]
            expected = item["sha256"].lower()
            revision = item["revision"]
            license_name = item["license"]
            artifact = item["artifact"]
        except (KeyError, AttributeError, TypeError) as exc:
            raise ModelDownloadError(f"Model lock entry is incomplete: {exc}") from exc

        if not all(isinstance(value, str) and value for value in (model_id, role, filename, url, revision, license_name, artifact)):
            raise ModelDownloadError("Model lock entries must contain non-empty string metadata.")
        if model_id in seen_ids:
            raise ModelDownloadError(f"Duplicate model ID in lock: {model_id}")
        seen_ids.add(model_id)
        if not SHA256_PATTERN.fullmatch(expected):
            raise ModelDownloadError(f"Invalid SHA-256 for model {model_id}.")
        if not url.startswith("https://"):
            raise ModelDownloadError(f"Refusing non-HTTPS model URL for {model_id}.")
        if Path(filename).name != filename or not filename.lower().endswith(".gguf"):
            raise ModelDownloadError(f"Invalid GGUF filename for model {model_id}.")

        manifest_item = manifest_by_id.get(model_id)
        if manifest_item is None:
            raise ModelDownloadError(f"Model {model_id} is missing from models/manifest.json.")
        if manifest_item.get("role") != role or manifest_item.get("artifact") != artifact:
            raise ModelDownloadError(f"Model lock and manifest disagree about role or artifact path for {model_id}.")
        target = _safe_artifact_path(data_root, artifact)
        plan.append({
            "id": model_id,
            "role": role,
            "filename": filename,
            "url": url,
            "sha256": expected,
            "revision": revision,
            "license": license_name,
            "target": target,
        })

    if not plan:
        raise ModelDownloadError("The model lock contains no model artifacts.")
    for required_role in ("generation", "embeddings"):
        if sum(item["role"] == required_role for item in plan) != 1:
            raise ModelDownloadError(f"Expected exactly one pinned model with role {required_role!r}.")
    return plan


def _read_resume_metadata(path: Path, url: str) -> dict | None:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(value, dict) or value.get("url") != url:
        return None
    return value


def _download_one(
    model: dict,
    *,
    opener: Callable = urlopen,
    progress: bool = True,
    progress_callback: Callable[[dict], None] | None = None,
) -> Path:
    target: Path = model["target"]
    target.parent.mkdir(parents=True, exist_ok=True)
    expected = model["sha256"]
    if target.is_file() and sha256_file(target) == expected:
        print(f"Already verified: {model['id']} ({target.name})")
        return target

    part = target.with_name(target.name + ".part")
    metadata_path = target.with_name(target.name + ".part.json")
    metadata = _read_resume_metadata(metadata_path, model["url"])
    offset = part.stat().st_size if part.is_file() and metadata is not None else 0
    if offset > MAX_MODEL_BYTES:
        offset = 0
    if offset == 0:
        part.unlink(missing_ok=True)
        metadata_path.unlink(missing_ok=True)

    headers = {
        "User-Agent": "VaultOfKnownText-model-installer/1.0",
        "Accept-Encoding": "identity",
    }
    if offset:
        headers["Range"] = f"bytes={offset}-"
        saved_etag = metadata.get("etag")
        if isinstance(saved_etag, str) and saved_etag:
            headers["If-Range"] = saved_etag

    request = Request(model["url"], headers=headers)
    try:
        response = opener(request, timeout=60, context=build_download_ssl_context())
    except HTTPError as exc:
        if exc.code == 416 and offset:
            # A stale/complete partial cannot be trusted without the pinned
            # digest. Restart cleanly rather than guessing at server state.
            part.unlink(missing_ok=True)
            metadata_path.unlink(missing_ok=True)
            return _download_one(model, opener=opener, progress=progress, progress_callback=progress_callback)
        raise ModelDownloadError(f"Download failed for {model['id']}: HTTP {exc.code} {exc.reason}") from exc
    except (URLError, TimeoutError, OSError) as exc:
        raise ModelDownloadError(f"Download failed for {model['id']}: {exc}") from exc

    try:
        status = getattr(response, "status", None) or response.getcode()
        final_url = response.geturl()
        if not final_url.lower().startswith("https://"):
            raise ModelDownloadError(f"Refusing an insecure redirect while downloading {model['id']}.")

        response_etag = response.headers.get("ETag")
        if status == 206:
            content_range = response.headers.get("Content-Range", "")
            match = CONTENT_RANGE_PATTERN.fullmatch(content_range.strip())
            if match is None or int(match.group(1)) != offset:
                raise ModelDownloadError(
                    f"Server returned an invalid byte range while resuming {model['id']}: {content_range!r}"
                )
            if offset and metadata and metadata.get("etag") and response_etag and metadata["etag"] != response_etag:
                raise ModelDownloadError(f"Model changed during a resumed download: {model['id']}.")
            total_size = None if match.group(3) == "*" else int(match.group(3))
            mode = "ab" if offset else "wb"
        elif status == 200:
            # Some mirrors ignore Range. A 200 response is a complete object,
            # so discard the old partial and write this response from byte 0.
            offset = 0
            total_size = None
            mode = "wb"
        else:
            raise ModelDownloadError(f"Unexpected HTTP status {status} downloading {model['id']}.")

        content_length = response.headers.get("Content-Length")
        response_length = int(content_length) if content_length and content_length.isdigit() else None
        if total_size is None and response_length is not None:
            total_size = offset + response_length
        if total_size is not None and (total_size <= 0 or total_size > MAX_MODEL_BYTES):
            raise ModelDownloadError(f"Unexpected model size for {model['id']}: {total_size} bytes.")

        _atomic_write_json(metadata_path, {
            "url": model["url"],
            "etag": response_etag or (metadata.get("etag") if metadata else None),
            "last_modified": response.headers.get("Last-Modified"),
        })

        received = 0
        next_report = 0
        try:
            with part.open(mode) as output:
                while True:
                    chunk = response.read(CHUNK_SIZE)
                    if not chunk:
                        break
                    received += len(chunk)
                    if offset + received > MAX_MODEL_BYTES:
                        raise ModelDownloadError(f"Model download exceeded the safety limit: {model['id']}.")
                    output.write(chunk)
                    downloaded = offset + received
                    if progress_callback:
                        progress_callback({
                            "phase": "model_download",
                            "asset_id": model["id"],
                            "bytes_received": downloaded,
                            "total_bytes": total_size,
                        })
                    if progress and not progress_callback and received >= next_report:
                        if total_size:
                            percent = min(100, downloaded * 100 // total_size)
                            print(f"\r  {model['id']}: {percent:3d}% ({downloaded:,}/{total_size:,} bytes)", end="", flush=True)
                        else:
                            print(f"\r  {model['id']}: {downloaded:,} bytes", end="", flush=True)
                        next_report = received + 32 * 1024 * 1024
                output.flush()
                os.fsync(output.fileno())
        except (OSError, URLError, TimeoutError, http.client.HTTPException) as exc:
            raise ModelDownloadError(
                f"Connection interrupted for {model['id']}; partial data was kept for resuming: {exc}"
            ) from exc

        if progress:
            print()
        if response_length is not None and received != response_length:
            raise ModelDownloadError(
                f"Incomplete response for {model['id']}: expected {response_length} bytes, received {received}. "
                "The partial file was kept for resuming."
            )
        actual_size = part.stat().st_size
        if total_size is not None and actual_size != total_size:
            raise ModelDownloadError(
                f"Incomplete model {model['id']}: expected {total_size} bytes, received {actual_size}. "
                "The partial file was kept for resuming."
            )
    finally:
        response.close()

    actual = sha256_file(part)
    if actual != expected:
        part.unlink(missing_ok=True)
        metadata_path.unlink(missing_ok=True)
        raise ModelDownloadError(
            f"SHA-256 mismatch for {model['id']}: expected {expected}, received {actual}. "
            "The incomplete or corrupt download was discarded."
        )

    part.replace(target)
    metadata_path.unlink(missing_ok=True)
    print(f"Installed and verified: {model['id']} -> {target}")
    return target


def install_models(
    lock_path: Path,
    manifest_path: Path,
    data_root: Path,
    *,
    only: set[str] | None = None,
    opener: Callable = urlopen,
    progress: bool = True,
    progress_callback: Callable[[dict], None] | None = None,
) -> list[Path]:
    plan = load_model_plan(lock_path, manifest_path, data_root)
    if only:
        unknown = only - {item["id"] for item in plan}
        if unknown:
            raise ModelDownloadError(f"Unknown model ID(s): {', '.join(sorted(unknown))}")
        plan = [item for item in plan if item["id"] in only]
    installed: list[Path] = []
    for model in plan:
        print(f"\nModel: {model['id']} | role: {model['role']} | license: {model['license']}")
        installed.append(_download_one(model, opener=opener, progress=progress, progress_callback=progress_callback))
    return installed


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--lock", type=Path, default=Path("runtime/lock.json"))
    parser.add_argument("--manifest", type=Path, default=Path("models/manifest.json"))
    parser.add_argument("--data-root", type=Path, default=get_data_root())
    parser.add_argument("--only", action="append", dest="only", help="Install only this model ID; may be repeated.")
    args = parser.parse_args()

    def emit_progress(event: dict) -> None:
        print(json.dumps({"type": "setup_progress", **event}), flush=True)

    try:
        paths = install_models(
            args.lock.resolve(),
            args.manifest.resolve(),
            args.data_root.resolve(),
            only=set(args.only) if args.only else None,
            progress=False,
            progress_callback=emit_progress,
        )
    except ModelDownloadError as exc:
        parser.exit(1, f"\nERROR: {exc}\n")
    print(f"\nModel setup complete. Verified {len(paths)} model artifact(s) under {args.data_root.resolve()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
