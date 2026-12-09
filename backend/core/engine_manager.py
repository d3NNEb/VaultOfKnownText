"""Select and expose the configured inference provider."""
from __future__ import annotations

from backend.engines.base import InferenceEngine
from backend.engines.registry import EngineRegistry


class EngineManager:
    """Owns one selected provider instance for the application process."""

    def __init__(self, provider_id: str = "llama_cpp", config: dict | None = None,
                 registry: EngineRegistry | None = None) -> None:
        self.registry = registry or EngineRegistry()
        self.provider_id = provider_id
        self.config = config or {}
        self._engine: InferenceEngine | None = None

    @property
    def engine(self) -> InferenceEngine:
        if self._engine is None:
            self._engine = self.registry.create(self.provider_id, self.config)
        return self._engine

    def select_provider(self, provider_id: str, config: dict | None = None) -> None:
        """Switch providers at runtime; callers must stop active jobs first."""
        # Construct first so a bad selection does not destroy the working provider.
        candidate = self.registry.create(provider_id, config or {})
        if self._engine is not None:
            self._engine.close()
        self.provider_id = provider_id
        self.config = config or {}
        self._engine = candidate

    def start(self) -> None:
        self.engine.start()

    def stop(self) -> None:
        if self._engine is not None:
            self._engine.stop()

    def close(self) -> None:
        if self._engine is not None:
            self._engine.close()
            self._engine = None
