"""Watched-folder registration and incremental library synchronization."""
from __future__ import annotations

import os
import threading
from datetime import datetime, timezone
from pathlib import Path
from contextlib import nullcontext
from typing import Any

from backend.core.database import connect
from backend.ingestion.embeddings import embed_document, get_embedding_status
from backend.ingestion.extractors import SUPPORTED_EXTENSIONS
from backend.ingestion.service import ingest_document


def add_watched_folder(
    database_path: Path,
    library_id: int,
    folder_path: str | Path,
    *,
    recursive: bool = True,
) -> int:
    """Register a local folder for one library and return its folder ID."""
    path = Path(folder_path).expanduser().resolve(strict=True)
    if not path.is_dir():
        raise ValueError(f"Watched folder is not a directory: {path}")

    with connect(database_path) as connection:
        if connection.execute("SELECT 1 FROM libraries WHERE id = ?", (library_id,)).fetchone() is None:
            raise ValueError(f"Library {library_id} does not exist.")

        existing = connection.execute(
            "SELECT id, library_id FROM folders WHERE path = ?", (str(path),)
        ).fetchone()
        if existing is not None:
            if int(existing["library_id"]) != library_id:
                raise ValueError("This folder is already assigned to a different library.")
            connection.execute(
                "UPDATE folders SET recursive = ?, enabled = 1 WHERE id = ?",
                (int(recursive), int(existing["id"])),
            )
            return int(existing["id"])

        cursor = connection.execute(
            """
            INSERT INTO folders(library_id, path, recursive, enabled)
            VALUES (?, ?, ?, 1)
            """,
            (library_id, str(path), int(recursive)),
        )
        return int(cursor.lastrowid)


def list_watched_folders(database_path: Path, library_id: int | None = None) -> list[dict[str, Any]]:
    """List registered folders, optionally scoped to a library."""
    with connect(database_path) as connection:
        if library_id is None:
            rows = connection.execute(
                "SELECT id, library_id, path, recursive, enabled, created_at FROM folders ORDER BY id"
            ).fetchall()
        else:
            rows = connection.execute(
                """
                SELECT id, library_id, path, recursive, enabled, created_at
                FROM folders WHERE library_id = ? ORDER BY id
                """,
                (library_id,),
            ).fetchall()
    return [dict(row) for row in rows]


def remove_watched_folder(database_path: Path, folder_id: int) -> bool:
    """Stop watching a folder but retain its already-indexed documents."""
    with connect(database_path) as connection:
        cursor = connection.execute("DELETE FROM folders WHERE id = ?", (folder_id,))
        return cursor.rowcount > 0


def register_folder_inventory(database_path: Path, folder_id: int) -> int:
    """Quickly register discovered file metadata as queued rows without reading file contents."""
    with connect(database_path) as connection:
        folder = connection.execute(
            "SELECT library_id, path, recursive FROM folders WHERE id = ? AND enabled = 1",
            (folder_id,),
        ).fetchone()
    if folder is None:
        raise ValueError(f"Watched folder {folder_id} does not exist or is disabled.")

    root = Path(str(folder["path"]))
    discovered: list[Path] = []

    def on_walk_error(_error: OSError) -> None:
        # The worker performs a complete scan before any stale-row deletion.
        # A partial inventory is still useful for immediate UI feedback.
        return

    for current_root, directories, filenames in os.walk(
        root, topdown=True, onerror=on_walk_error, followlinks=False
    ):
        if not bool(folder["recursive"]):
            directories[:] = []
        else:
            directories[:] = [
                name for name in directories
                if not (Path(current_root) / name).is_symlink()
            ]
        for filename in filenames:
            candidate = Path(current_root) / filename
            if candidate.suffix.lower() in SUPPORTED_EXTENSIONS and not candidate.is_symlink():
                discovered.append(candidate.resolve())

    with connect(database_path) as connection:
        excluded = {
            str(row["path"])
            for row in connection.execute(
                "SELECT path FROM excluded_documents WHERE library_id = ?",
                (int(folder["library_id"]),),
            ).fetchall()
        }
    discovered = [path for path in discovered if str(path) not in excluded]

    with connect(database_path) as connection:
        for path in discovered:
            try:
                stat = path.stat()
            except OSError:
                continue
            connection.execute(
                """
                INSERT INTO documents(
                    library_id, folder_id, path, filename, extension, sha256,
                    size_bytes, modified_at, status
                ) VALUES (?, ?, ?, ?, ?, '', ?, ?, 'queued')
                ON CONFLICT(library_id, path) DO UPDATE SET
                    folder_id = excluded.folder_id
                """,
                (
                    int(folder["library_id"]), folder_id, str(path), path.name,
                    path.suffix.lower(), stat.st_size,
                    datetime.fromtimestamp(stat.st_mtime, timezone.utc).isoformat(),
                ),
            )
    return len(discovered)


def _sync_folder(
    database_path: Path,
    folder_id: int,
    engine: Any | None = None,
    *,
    engine_lock: Any | None = None,
    batch_size: int = 32,
) -> dict[str, Any]:
    """Synchronize one registered folder with the library index.

    A missing/unavailable root or incomplete directory traversal never triggers
    deletion. Source files are read only. New/changed documents are ingested
    transactionally; embeddings are generated when the local engine is ready.
    """
    with connect(database_path) as connection:
        folder = connection.execute(
            "SELECT id, library_id, path, recursive, enabled FROM folders WHERE id = ?",
            (folder_id,),
        ).fetchone()
    if folder is None:
        raise ValueError(f"Watched folder {folder_id} does not exist.")
    if not folder["enabled"]:
        raise ValueError(f"Watched folder {folder_id} is disabled.")

    root = Path(str(folder["path"]))
    if not root.exists() or not root.is_dir():
        raise FileNotFoundError(f"Watched folder is unavailable; index was left unchanged: {root}")

    discovered: list[Path] = []
    scan_errors: list[dict[str, str]] = []

    def on_walk_error(error: OSError) -> None:
        scan_errors.append({"path": str(getattr(error, "filename", root)), "error": str(error)})

    for current_root, directories, filenames in os.walk(root, topdown=True, onerror=on_walk_error, followlinks=False):
        if not bool(folder["recursive"]):
            directories[:] = []
        else:
            directories[:] = [name for name in directories if not (Path(current_root) / name).is_symlink()]
        for filename in filenames:
            candidate = Path(current_root) / filename
            if candidate.suffix.lower() in SUPPORTED_EXTENSIONS and not candidate.is_symlink():
                discovered.append(candidate.resolve())

    discovered.sort(key=lambda item: str(item).casefold())
    with connect(database_path) as connection:
        excluded = {
            str(row["path"])
            for row in connection.execute(
                "SELECT path FROM excluded_documents WHERE library_id = ?",
                (int(folder["library_id"]),),
            ).fetchall()
        }
    discovered = [path for path in discovered if str(path) not in excluded]
    summary: dict[str, Any] = {
        "folder_id": folder_id,
        "library_id": int(folder["library_id"]),
        "folder_path": str(root),
        "discovered": len(discovered),
        "indexed": 0,
        "unchanged": 0,
        "embedded": 0,
        "deleted": 0,
        "pending_embeddings": 0,
        "errors": scan_errors,
    }

    engine_ready = False
    if engine is not None:
        try:
            lock = engine_lock if engine_lock is not None else nullcontext()
            with lock:
                status = engine.status()
            engine_ready = status.state == "ready" and "embeddings" in status.capabilities
        except Exception as exc:
            summary["errors"].append({"path": "<inference engine>", "error": str(exc)})

    discovered_paths = {str(path) for path in discovered}
    for path in discovered:
        try:
            result = ingest_document(database_path, int(folder["library_id"]), path)
            with connect(database_path) as connection:
                excluded = connection.execute(
                    "SELECT 1 FROM excluded_documents WHERE library_id = ? AND path = ?",
                    (int(folder["library_id"]), str(path)),
                ).fetchone()
                if excluded is not None:
                    # A user may remove a document while this scan is running.
                    # Respect that newer explicit choice instead of re-adding it.
                    connection.execute(
                        "DELETE FROM documents WHERE id = ? AND library_id = ?",
                        (result.document_id, int(folder["library_id"])),
                    )
                    continue
                connection.execute(
                    """
                    UPDATE documents
                    SET folder_id = ?
                    WHERE id = ? AND library_id = ?
                    """,
                    (folder_id, result.document_id, int(folder["library_id"])),
                )
            if result.status == "unchanged":
                summary["unchanged"] += 1
            else:
                summary["indexed"] += 1

            embedding_status = get_embedding_status(database_path, result.document_id)
            if not embedding_status["complete"]:
                with connect(database_path) as connection:
                    connection.execute(
                        "UPDATE documents SET status = ?, error_message = NULL WHERE id = ?",
                        ("processing" if engine_ready else "queued", result.document_id),
                    )
                if engine_ready:
                    lock = engine_lock if engine_lock is not None else nullcontext()
                    with lock:
                        embed_document(
                            database_path,
                            result.document_id,
                            engine,
                            batch_size=batch_size,
                        )
                    with connect(database_path) as connection:
                        connection.execute(
                            "UPDATE documents SET status = 'indexed', error_message = NULL WHERE id = ?",
                            (result.document_id,),
                        )
                    summary["embedded"] += 1
                else:
                    summary["pending_embeddings"] += 1
            elif result.status == "unchanged":
                with connect(database_path) as connection:
                    connection.execute(
                        "UPDATE documents SET status = 'indexed' WHERE id = ? AND status != 'error'",
                        (result.document_id,),
                    )
        except Exception as exc:
            with connect(database_path) as connection:
                connection.execute(
                    """
                    UPDATE documents SET status = 'error', error_message = ?
                    WHERE library_id = ? AND path = ? AND folder_id = ?
                    """,
                    (str(exc), int(folder["library_id"]), str(path), folder_id),
                )
            summary["errors"].append({"path": str(path), "error": str(exc)})

    # If any part of the tree could not be enumerated, preserve all existing
    # records. Otherwise files absent from a complete scan are true deletions.
    if not scan_errors:
        with connect(database_path) as connection:
            tracked = connection.execute(
                "SELECT id, path FROM documents WHERE folder_id = ?",
                (folder_id,),
            ).fetchall()
            stale_ids = [
                int(row["id"]) for row in tracked
                if str(row["path"]) not in discovered_paths
            ]
            for document_id in stale_ids:
                connection.execute("DELETE FROM documents WHERE id = ?", (document_id,))
            summary["deleted"] = len(stale_ids)

    return summary


_SYNC_LOCK = threading.RLock()


def sync_folder(
    database_path: Path,
    folder_id: int,
    engine: Any | None = None,
    *,
    engine_lock: Any | None = None,
    batch_size: int = 32,
) -> dict[str, Any]:
    """Serialize folder scans so manual sync and background polling cannot race."""
    with _SYNC_LOCK:
        return _sync_folder(
            database_path,
            folder_id,
            engine,
            engine_lock=engine_lock,
            batch_size=batch_size,
        )
