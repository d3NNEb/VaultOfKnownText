"""Polling background service for registered document folders."""
from __future__ import annotations

import threading
from typing import Any

from backend.core.database import connect
from backend.ingestion.folders import sync_folder


class FolderWatcher:
    """Periodically synchronize enabled folders without writing to backend stdout."""

    def __init__(self, database_path, engines, *, engine_lock=None) -> None:
        self.database_path = database_path
        self.engines = engines
        self.engine_lock = engine_lock
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._interval_seconds = 30
        self._guard = threading.RLock()
        self._last_runs: list[dict[str, Any]] = []
        self._last_error: str | None = None

    def start(self, interval_seconds: int = 30) -> dict[str, Any]:
        if isinstance(interval_seconds, bool) or not isinstance(interval_seconds, int):
            raise ValueError("interval_seconds must be an integer.")
        if not 5 <= interval_seconds <= 3600:
            raise ValueError("interval_seconds must be between 5 and 3600.")
        with self._guard:
            if self._thread is not None and self._thread.is_alive():
                return self.status()
            self._interval_seconds = interval_seconds
            self._stop_event.clear()
            self._thread = threading.Thread(
                target=self._run,
                name="VaultOfKnownText-FolderWatcher",
                daemon=True,
            )
            self._thread.start()
        return self.status()

    def _run(self) -> None:
        while not self._stop_event.is_set():
            try:
                with connect(self.database_path) as connection:
                    folder_ids = [
                        int(row["id"])
                        for row in connection.execute(
                            "SELECT id FROM folders WHERE enabled = 1 ORDER BY id"
                        ).fetchall()
                    ]
                results = []
                errors = []
                for folder_id in folder_ids:
                    try:
                        results.append(
                            sync_folder(
                                self.database_path,
                                folder_id,
                                self.engines.engine,
                                engine_lock=self.engine_lock,
                            )
                        )
                    except Exception as exc:
                        errors.append(f"Folder {folder_id}: {exc}")
                with self._guard:
                    self._last_runs = results[-20:]
                    self._last_error = "; ".join(errors) if errors else None
            except Exception as exc:
                with self._guard:
                    self._last_error = str(exc)
            self._stop_event.wait(self._interval_seconds)

    def stop(self) -> dict[str, Any]:
        self._stop_event.set()
        thread = self._thread
        if thread is not None and thread.is_alive():
            thread.join()
        with self._guard:
            if thread is not None and not thread.is_alive():
                self._thread = None
        return self.status()

    def status(self) -> dict[str, Any]:
        with self._guard:
            running = self._thread is not None and self._thread.is_alive()
            return {
                "running": running,
                "interval_seconds": self._interval_seconds,
                "last_runs": list(self._last_runs),
                "last_error": self._last_error,
            }
