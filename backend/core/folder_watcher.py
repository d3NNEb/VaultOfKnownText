"""Single-worker queue for watched-folder synchronization."""
from __future__ import annotations

import threading
import time
from typing import Any

from backend.core.database import connect
from backend.ingestion.folders import sync_folder


class FolderWatcher:
    """Run one folder sync at a time without blocking the JSONL command loop."""

    def __init__(self, database_path, engines, *, engine_lock=None) -> None:
        self.database_path = database_path
        self.engines = engines
        self.engine_lock = engine_lock
        self._stop_event = threading.Event()
        self._condition = threading.Condition(threading.RLock())
        self._thread: threading.Thread | None = None
        self._interval_seconds = 30
        self._queue: list[int] = []
        self._queued: set[int] = set()
        self._active_folder_id: int | None = None
        self._last_runs: list[dict[str, Any]] = []
        self._last_error: str | None = None

    def _enabled_folder_ids(self) -> list[int]:
        with connect(self.database_path) as connection:
            return [
                int(row["id"])
                for row in connection.execute(
                    "SELECT id FROM folders WHERE enabled = 1 ORDER BY id"
                ).fetchall()
            ]

    def start(self, interval_seconds: int = 30) -> dict[str, Any]:
        if isinstance(interval_seconds, bool) or not isinstance(interval_seconds, int):
            raise ValueError("interval_seconds must be an integer.")
        if not 5 <= interval_seconds <= 3600:
            raise ValueError("interval_seconds must be between 5 and 3600.")
        with self._condition:
            self._interval_seconds = interval_seconds
            if self._thread is not None and self._thread.is_alive():
                return self.status()
            self._stop_event.clear()
            self._queue_enabled_folders_locked()
            self._thread = threading.Thread(
                target=self._run,
                name="VaultOfKnownText-FolderQueue",
                daemon=True,
            )
            self._thread.start()
            return self.status()

    def _queue_enabled_folders_locked(self) -> None:
        for folder_id in self._enabled_folder_ids():
            if folder_id != self._active_folder_id and folder_id not in self._queued:
                self._queue.append(folder_id)
                self._queued.add(folder_id)

    def request_sync(self, folder_id: int) -> dict[str, Any]:
        with self._condition:
            with connect(self.database_path) as connection:
                exists = connection.execute(
                    "SELECT 1 FROM folders WHERE id = ? AND enabled = 1",
                    (folder_id,),
                ).fetchone()
            if exists is None:
                raise ValueError(f"Watched folder {folder_id} does not exist or is disabled.")
            if folder_id not in self._queued:
                # Queue a follow-up pass even when this folder is currently
                # being processed; this makes an explicit retry reliable.
                self._queue.append(folder_id)
                self._queued.add(folder_id)
                with connect(self.database_path) as connection:
                    connection.execute(
                        """
                        UPDATE documents
                        SET status = 'queued', error_message = NULL
                        WHERE folder_id = ? AND status = 'error'
                        """,
                        (folder_id,),
                    )
            self._condition.notify_all()
            return self.status()

    def _run(self) -> None:
        next_poll = time.monotonic() + self._interval_seconds
        while not self._stop_event.is_set():
            folder_id: int | None = None
            with self._condition:
                while not self._stop_event.is_set() and not self._queue:
                    remaining = next_poll - time.monotonic()
                    if remaining <= 0:
                        self._queue_enabled_folders_locked()
                        next_poll = time.monotonic() + self._interval_seconds
                        break
                    self._condition.wait(timeout=remaining)
                if self._stop_event.is_set():
                    return
                if self._queue:
                    folder_id = self._queue.pop(0)
                    self._queued.discard(folder_id)
                    self._active_folder_id = folder_id

            if folder_id is None:
                continue

            try:
                result = sync_folder(
                    self.database_path,
                    folder_id,
                    self.engines.engine,
                    engine_lock=self.engine_lock,
                )
                with self._condition:
                    self._last_runs = [result, *self._last_runs][:20]
                    self._last_error = None
            except Exception as exc:
                with self._condition:
                    self._last_error = f"Folder {folder_id}: {exc}"
            finally:
                with self._condition:
                    self._active_folder_id = None
                    next_poll = time.monotonic() + self._interval_seconds
                    self._condition.notify_all()

    def stop(self) -> dict[str, Any]:
        self._stop_event.set()
        with self._condition:
            self._condition.notify_all()
            thread = self._thread
        if thread is not None and thread.is_alive():
            thread.join()
        with self._condition:
            if thread is not None and not thread.is_alive():
                self._thread = None
        return self.status()

    def status(self) -> dict[str, Any]:
        with self._condition:
            running = self._thread is not None and self._thread.is_alive()
            return {
                "running": running,
                "interval_seconds": self._interval_seconds,
                "active_folder_id": self._active_folder_id,
                "queued_folder_ids": list(self._queue),
                "last_runs": list(self._last_runs),
                "last_error": self._last_error,
            }
