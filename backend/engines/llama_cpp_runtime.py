"""Application-owned llama.cpp server lifecycle."""
from __future__ import annotations

import json
import os
from pathlib import Path
import socket

from backend.core.paths import ensure_app_directories
from backend.core.process_supervisor import ProcessSupervisor, ProcessSupervisorError, ServerSpec


class LlamaCppRuntimeError(RuntimeError):
    """Raised when the local llama.cpp runtime cannot be prepared."""


class LlamaCppRuntime:
    """Starts generation and embedding servers, preferring CUDA with CPU fallback."""

    def __init__(
        self,
        executable: Path,
        generation_model: Path,
        embedding_model: Path,
        *,
        cpu_executable: Path | None = None,
        supervisor: ProcessSupervisor | None = None,
        startup_timeout_seconds: float = 300.0,
        context_size: int = 4096,
        gpu_layers: str = "all",
        backend_preference: str = "auto",
    ) -> None:
        self.executable = Path(executable)
        self.cpu_executable = Path(cpu_executable) if cpu_executable is not None else None
        self.generation_model = Path(generation_model)
        self.embedding_model = Path(embedding_model)
        self.supervisor = supervisor or ProcessSupervisor()
        if startup_timeout_seconds <= 0 or context_size <= 0:
            raise ValueError("Startup timeout and context size must be greater than zero.")
        if not (gpu_layers in {"all", "auto"} or gpu_layers.isdigit()):
            raise ValueError("GPU layers must be 'all', 'auto', or a non-negative integer.")
        if backend_preference not in {"auto", "cuda", "cpu"}:
            raise ValueError("Backend preference must be 'auto', 'cuda', or 'cpu'.")
        self.startup_timeout_seconds = startup_timeout_seconds
        self.context_size = context_size
        self.gpu_layers = gpu_layers
        self.backend_preference = backend_preference
        self.chat_url: str | None = None
        self.embedding_url: str | None = None
        self.selected_backend: str | None = None

    @classmethod
    def from_application_layout(cls) -> "LlamaCppRuntime":
        # In development this resolves to the repository root; in the packaged
        # app it resolves to Electron's process.resourcesPath.
        resource_root = Path(__file__).resolve().parents[2]
        if not (resource_root / "runtime").is_dir():
            resource_root = resource_root / "resources"

        runtime_dir = resource_root / "runtime"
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
            raise LlamaCppRuntimeError(
                "The model manifest does not define valid generation and embedding artifacts."
            ) from exc

        if generation_relative.is_absolute() or embedding_relative.is_absolute():
            raise LlamaCppRuntimeError("Model manifest artifact paths must be relative.")
        data_root = ensure_app_directories()["root"]
        # Packaged builds keep large runtime binaries in the writable per-user
        # data directory; development builds may still use staged resources.
        user_runtime_dir = data_root / "runtime"
        if not (runtime_dir / "cuda" / "llama-server.exe").is_file() and (
            user_runtime_dir / "cuda" / "llama-server.exe"
        ).is_file():
            runtime_dir = user_runtime_dir
        resource_root_resolved = resource_root.resolve()
        data_root_resolved = data_root.resolve()

        def resolve_model_path(relative_path: Path) -> Path:
            if relative_path.is_absolute() or ".." in relative_path.parts:
                raise LlamaCppRuntimeError("Model manifest artifact paths must be safe relative paths.")
            bundled_path = (resource_root / relative_path).resolve()
            if not bundled_path.is_relative_to(resource_root_resolved):
                raise LlamaCppRuntimeError("Bundled model path escapes the application resources directory.")
            if bundled_path.is_file():
                return bundled_path
            user_model_path = (data_root / relative_path).resolve()
            if not user_model_path.is_relative_to(data_root_resolved):
                raise LlamaCppRuntimeError("Model path escapes the application data directory.")
            return user_model_path

        generation_model = resolve_model_path(generation_relative)
        embedding_location = resolve_model_path(embedding_relative)
        if embedding_location.is_dir():
            candidates = sorted(embedding_location.glob("*.gguf"))
            if len(candidates) > 1:
                raise LlamaCppRuntimeError(
                    f"Expected one embedding GGUF in {embedding_location}, found {len(candidates)}."
                )
            embedding_model = candidates[0] if candidates else embedding_location / "embedding-model.gguf"
        else:
            embedding_model = embedding_location

        preference = os.environ.get("VOKT_INFERENCE_BACKEND", "auto").strip().lower()
        if preference not in {"auto", "cuda", "cpu"}:
            raise LlamaCppRuntimeError(
                "VOKT_INFERENCE_BACKEND must be 'auto', 'cuda', or 'cpu'."
            )

        return cls(
            runtime_dir / "cuda" / "llama-server.exe",
            generation_model,
            embedding_model,
            cpu_executable=runtime_dir / "cpu" / "llama-server.exe",
            backend_preference=preference,
        )

    @staticmethod
    def _free_loopback_port() -> int:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
            listener.bind(("127.0.0.1", 0))
            return int(listener.getsockname()[1])

    def _server_specs(self, executable: Path, gpu_layers: str) -> list[ServerSpec]:
        chat_port = self._free_loopback_port()
        embedding_port = self._free_loopback_port()
        while embedding_port == chat_port:
            embedding_port = self._free_loopback_port()

        common = [str(executable)]
        chat_command = common + [
            "--model", str(self.generation_model),
            "--host", "127.0.0.1",
            "--port", str(chat_port),
            "--ctx-size", str(self.context_size),
            "--n-gpu-layers", gpu_layers,
            "--no-ui",
        ]
        embedding_command = common + [
            "--model", str(self.embedding_model),
            "--host", "127.0.0.1",
            "--port", str(embedding_port),
            "--embedding",
            "--n-gpu-layers", gpu_layers,
            "--no-ui",
        ]
        return [
            ServerSpec(
                name="generation",
                command=tuple(chat_command),
                health_url=f"http://127.0.0.1:{chat_port}/health",
                startup_timeout_seconds=self.startup_timeout_seconds,
                cwd=str(executable.parent),
            ),
            ServerSpec(
                name="embeddings",
                command=tuple(embedding_command),
                health_url=f"http://127.0.0.1:{embedding_port}/health",
                startup_timeout_seconds=self.startup_timeout_seconds,
                cwd=str(executable.parent),
            ),
        ]

    def start(self) -> tuple[str, str]:
        if self.supervisor.running_names:
            raise LlamaCppRuntimeError("The llama.cpp runtime is already running.")
        # Clear exited child records so a crashed runtime can be started again.
        if self.supervisor.status():
            self.supervisor.stop()

        for label, path in (
            ("generation model", self.generation_model),
            ("embedding model", self.embedding_model),
        ):
            if not path.is_file():
                raise LlamaCppRuntimeError(f"Required {label} is missing: {path}")

        candidates: list[tuple[str, Path, str]] = []
        if self.backend_preference in {"auto", "cuda"} and self.executable.is_file():
            candidates.append(("cuda", self.executable, self.gpu_layers))
        if self.backend_preference in {"auto", "cpu"} and self.cpu_executable is not None and self.cpu_executable.is_file():
            candidates.append(("cpu", self.cpu_executable, "0"))
        if not candidates:
            raise LlamaCppRuntimeError(
                f"No installed llama.cpp runtime matches backend preference '{self.backend_preference}'. "
                f"CUDA executable: {self.executable}; CPU executable: {self.cpu_executable}"
            )

        failures: list[str] = []
        for backend, executable, gpu_layers in candidates:
            specs = self._server_specs(executable, gpu_layers)
            try:
                self.supervisor.start(specs)
            except ProcessSupervisorError as exc:
                failures.append(f"{backend}: {exc}")
                self.supervisor.stop()
                continue

            self.chat_url = specs[0].health_url.removesuffix("/health")
            self.embedding_url = specs[1].health_url.removesuffix("/health")
            self.selected_backend = backend
            return self.chat_url, self.embedding_url

        raise LlamaCppRuntimeError(
            "Could not start llama.cpp using any installed backend. " + " | ".join(failures)
        )

    def status(self) -> dict[str, dict[str, object]]:
        return self.supervisor.status()

    def stop(self) -> None:
        self.supervisor.stop()
        self.chat_url = None
        self.embedding_url = None
        self.selected_backend = None
