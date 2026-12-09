"""Supervise local inference server child processes.

This module is provider-agnostic. It never invokes a shell and only accepts
HTTP health-check URLs on loopback interfaces.
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
import subprocess
import threading
import time
from typing import Callable, Mapping, Sequence
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse
from urllib.request import Request, urlopen


class ProcessSupervisorError(RuntimeError):
    """Raised when a managed server cannot start or remain healthy."""


@dataclass(frozen=True)
class ServerSpec:
    name: str
    command: tuple[str, ...]
    health_url: str
    startup_timeout_seconds: float = 90.0
    poll_interval_seconds: float = 0.25
    cwd: str | None = None
    env: Mapping[str, str] | None = None

    def __post_init__(self) -> None:
        if not self.name.strip():
            raise ValueError("Server name must not be blank.")
        if not self.command or any(not isinstance(part, str) or not part for part in self.command):
            raise ValueError("Server command must be a non-empty sequence of strings.")
        parsed = urlparse(self.health_url)
        if (
            parsed.scheme != "http"
            or parsed.hostname not in {"127.0.0.1", "localhost", "::1"}
            or parsed.port is None
            or parsed.path not in {"", "/", "/health"}
            or parsed.query
            or parsed.fragment
        ):
            raise ValueError("Health URL must be an HTTP loopback URL with an optional /health path.")
        if self.startup_timeout_seconds <= 0 or self.poll_interval_seconds <= 0:
            raise ValueError("Startup timeout and poll interval must be greater than zero.")


@dataclass
class _ManagedProcess:
    spec: ServerSpec
    process: subprocess.Popen
    stderr_lines: deque[str] = field(default_factory=lambda: deque(maxlen=100))
    stderr_thread: threading.Thread | None = None
    ready: bool = False


def probe_health(url: str, timeout_seconds: float = 1.0) -> bool:
    """Return True only for HTTP 200 with the documented ready status."""
    health_url = url.rstrip("/")
    if not health_url.endswith("/health"):
        health_url += "/health"
    request = Request(health_url, headers={"Accept": "application/json"}, method="GET")
    try:
        with urlopen(request, timeout=timeout_seconds) as response:
            import json
            import urllib.error
            payload = json.loads(response.read().decode("utf-8"))
            return response.status == 200 and isinstance(payload, dict) and payload.get("status") == "ok"
    except (HTTPError, URLError, TimeoutError, OSError, ValueError):
        return False


class ProcessSupervisor:
    """Owns a group of local server processes and their readiness lifecycle."""

    def __init__(
        self,
        *,
        process_factory: Callable[..., subprocess.Popen] = subprocess.Popen,
        health_probe: Callable[[str], bool] = probe_health,
        terminate_timeout_seconds: float = 5.0,
    ) -> None:
        if terminate_timeout_seconds <= 0:
            raise ValueError("Terminate timeout must be greater than zero.")
        self._process_factory = process_factory
        self._health_probe = health_probe
        self._terminate_timeout_seconds = terminate_timeout_seconds
        self._managed: dict[str, _ManagedProcess] = {}

    @property
    def running_names(self) -> tuple[str, ...]:
        return tuple(name for name, item in self._managed.items() if item.process.poll() is None)

    def start(self, specs: Sequence[ServerSpec]) -> None:
        if not specs:
            raise ValueError("At least one server specification is required.")
        if self._managed:
            raise ProcessSupervisorError("Servers are already managed; stop them before starting again.")
        names = [spec.name for spec in specs]
        if len(names) != len(set(names)):
            raise ValueError("Server names must be unique.")

        try:
            for spec in specs:
                self._start_one(spec)
        except Exception:
            self.stop()
            raise

    def _start_one(self, spec: ServerSpec) -> None:
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        kwargs = {
            "cwd": spec.cwd,
            "env": dict(spec.env) if spec.env is not None else None,
            "stdin": subprocess.DEVNULL,
            "stdout": subprocess.DEVNULL,
            "stderr": subprocess.PIPE,
            "text": True,
            "encoding": "utf-8",
            "errors": "replace",
            "shell": False,
        }
        if creationflags:
            kwargs["creationflags"] = creationflags

        try:
            process = self._process_factory(list(spec.command), **kwargs)
        except OSError as exc:
            raise ProcessSupervisorError(f"Could not launch {spec.name}: {exc}") from exc

        managed = _ManagedProcess(spec=spec, process=process)
        self._managed[spec.name] = managed
        managed.stderr_thread = threading.Thread(
            target=self._capture_stderr,
            args=(managed,),
            name=f"stderr-{spec.name}",
            daemon=True,
        )
        managed.stderr_thread.start()

        deadline = time.monotonic() + spec.startup_timeout_seconds
        while time.monotonic() < deadline:
            return_code = process.poll()
            if return_code is not None:
                detail = self._stderr_detail(managed)
                raise ProcessSupervisorError(
                    f"{spec.name} exited before becoming ready (exit code {return_code}).{detail}"
                )
            if self._health_probe(spec.health_url):
                managed.ready = True
                return
            time.sleep(min(spec.poll_interval_seconds, max(0.0, deadline - time.monotonic())))

        detail = self._stderr_detail(managed)
        raise ProcessSupervisorError(
            f"{spec.name} did not become ready within {spec.startup_timeout_seconds:g} seconds.{detail}"
        )

    @staticmethod
    def _capture_stderr(managed: _ManagedProcess) -> None:
        stream = managed.process.stderr
        if stream is None:
            return
        try:
            for line in stream:
                managed.stderr_lines.append(line.rstrip())
        except (OSError, ValueError):
            pass

    @staticmethod
    def _stderr_detail(managed: _ManagedProcess) -> str:
        lines = list(managed.stderr_lines)
        return "" if not lines else " Recent stderr: " + " | ".join(lines[-12:])

    def status(self) -> dict[str, dict[str, object]]:
        result: dict[str, dict[str, object]] = {}
        for name, managed in self._managed.items():
            return_code = managed.process.poll()
            if return_code is not None:
                state = "exited"
            elif managed.ready:
                state = "ready"
            else:
                state = "starting"
            result[name] = {
                "state": state,
                "pid": managed.process.pid,
                "return_code": return_code,
                "stderr": list(managed.stderr_lines)[-12:],
            }
        return result

    def stop(self) -> None:
        for managed in reversed(list(self._managed.values())):
            process = managed.process
            if process.poll() is None:
                try:
                    process.terminate()
                    process.wait(timeout=self._terminate_timeout_seconds)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=self._terminate_timeout_seconds)
                except OSError:
                    if process.poll() is None:
                        process.kill()
                        process.wait(timeout=self._terminate_timeout_seconds)
            if managed.stderr_thread is not None:
                managed.stderr_thread.join(timeout=0.5)
            if process.stderr is not None:
                try:
                    process.stderr.close()
                except OSError:
                    pass
        self._managed.clear()
