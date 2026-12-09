"""Application-owned llama.cpp server lifecycle."""
from __future__ import annotations

import json
from pathlib import Path
import socket

from backend.core.paths import ensure_app_directories
from backend.core.process_supervisor import ProcessSupervisor, ProcessSupervisorError, ServerSpec


class LlamaCppRuntimeError(RuntimeError):
    """Raised when the local llama.cpp runtime cannot be prepared."""


class LlamaCppRuntime:
    """Starts and stops the generation and embedding llama-server processes."""

    def __init__(
        self,
        executable: Path,
        generation_model: Path,
        embedding_model: Path,
        *,
        supervisor: ProcessSupervisor | None = None,
        startup_timeout_seconds: float = 300.0,
        context_size: int = 4096,
        gpu_layers: str = "all",
    ) -> None:
        self.executable = Path(executable)
        self.generation_model = Path(generation_model)
        self.embedding_model = Path(embedding_model)
        self.supervisor = supervisor or ProcessSupervisor()
        if startup_timeout_seconds <= 0 or context_size <= 0:
            raise ValueError("Startup timeout and context size must be greater than zero.")
        if not (gpu_layers in {"all", "auto"} or gpu_layers.isdigit()):
            raise ValueError("GPU layers must be 'all', 'auto', or a non-negative integer.")
        self.startup_timeout_seconds = startup_timeout_seconds
        self.context_size = context_size
        self.gpu_layers = gpu_layers
        self.chat_url: str | None = None
        self.embedding_url: str | None = None

    @classmethod
    def from_application_layout(cls) -> "LlamaCppRuntime":
        # In development this resolves to the repository root; in the packaged
        # app it resolves to Electron's process.resourcesPath.
        resource_root = Path(__file__).resolve().parents[2]
        runtime_dir = resource_root / "runtime"
        if not runtime_dir.is_dir():
            runtime_dir = resource_root / "resources" / "runtime"

        manifest_path = resource_root / "models" / "manifest.json"
        if not manifest_path.is_file():
            raise LlamaCppRuntimeError(f"Model manifest is missing: {manifest_path}")
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            entries = {item["role"]: item for item in manifest["models"]}
            generation_entry = entries["generation"]
            embedding_entry = entries["embeddings"]
            generation_relative = Path(generation_entry["artifact"])
            embedding_relative = Path(embedding_entry["artifact"])
        except (KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
            raise LlamaCppRuntimeError("The model manifest does not define valid generation and embedding artifacts.") from exc

        if generation_relative.is_absolute() or embedding_relative.is_absolute():
            raise LlamaCppRuntimeError("Model manifest artifact paths must be relative.")
        data_root = ensure_app_directories()["root"]
        generation_model = (data_root / generation_relative).resolve()
        embedding_location = (data_root / embedding_relative).resolve()
        data_root_resolved = data_root.resolve()
        if not generation_model.is_relative_to(data_root_resolved) or not embedding_location.is_relative_to(data_root_resolved):
            raise LlamaCppRuntimeError("Model manifest artifact paths must remain inside the application data directory.")
        if embedding_location.is_dir():
            candidates = sorted(embedding_location.glob("*.gguf"))
            if len(candidates) > 1:
                raise LlamaCppRuntimeError(
                    f"Expected one embedding GGUF in {embedding_location}, found {len(candidates)}."
                )
            embedding_model = candidates[0] if candidates else embedding_location / "embedding-model.gguf"
        else:
            embedding_model = embedding_location

        return cls(
            runtime_dir / "llama-server.exe",
            generation_model,
            embedding_model,
        )

    @staticmethod
    def _free_loopback_port() -> int:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
            listener.bind(("127.0.0.1", 0))
            return int(listener.getsockname()[1])

    def start(self) -> tuple[str, str]:
        if self.supervisor.running_names:
            raise LlamaCppRuntimeError("The llama.cpp runtime is already running.")
        # Clear exited child records so a crashed runtime can be started again.
        if self.supervisor.status():
            self.supervisor.stop()
        for label, path in (
            ("llama-server executable", self.executable),
            ("generation model", self.generation_model),
            ("embedding model", self.embedding_model),
        ):
            if not path.is_file():
                raise LlamaCppRuntimeError(f"Required {label} is missing: {path}")

        chat_port = self._free_loopback_port()
        embedding_port = self._free_loopback_port()
        while embedding_port == chat_port:
            embedding_port = self._free_loopback_port()

        common = [
            str(self.executable),
        ]
        chat_command = common + [
            "--model", str(self.generation_model),
            "--host", "127.0.0.1",
            "--port", str(chat_port),
            "--ctx-size", str(self.context_size),
            "--n-gpu-layers", self.gpu_layers,
            "--no-ui",
        ]
        embedding_command = common + [
            "--model", str(self.embedding_model),
            "--host", "127.0.0.1",
            "--port", str(embedding_port),
            "--embedding",
            "--n-gpu-layers", self.gpu_layers,
            "--no-ui",
        ]
        specs = [
            ServerSpec(
                name="generation",
                command=tuple(chat_command),
                health_url=f"http://127.0.0.1:{chat_port}/health",
                startup_timeout_seconds=self.startup_timeout_seconds,
            ),
            ServerSpec(
                name="embeddings",
                command=tuple(embedding_command),
                health_url=f"http://127.0.0.1:{embedding_port}/health",
                startup_timeout_seconds=self.startup_timeout_seconds,
            ),
        ]
        try:
            self.supervisor.start(specs)
        except ProcessSupervisorError as exc:
            raise LlamaCppRuntimeError(str(exc)) from exc

        self.chat_url = f"http://127.0.0.1:{chat_port}"
        self.embedding_url = f"http://127.0.0.1:{embedding_port}"
        return self.chat_url, self.embedding_url

    def status(self) -> dict[str, dict[str, object]]:
        return self.supervisor.status()

    def stop(self) -> None:
        self.supervisor.stop()
        self.chat_url = None
        self.embedding_url = None
