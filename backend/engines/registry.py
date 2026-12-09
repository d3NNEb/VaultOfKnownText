"""Explicit provider registry; no dynamic imports or user-controlled module loading."""
from __future__ import annotations

from typing import Callable

from backend.engines.base import InferenceEngine
from backend.engines.llama_cpp import LlamaCppEngine
from backend.engines.llama_cpp_runtime import LlamaCppRuntime

EngineFactory = Callable[[dict], InferenceEngine]


class EngineRegistry:
    def __init__(self) -> None:
        self._factories: dict[str, EngineFactory] = {}
        self.register("llama_cpp", lambda config: LlamaCppEngine(
            chat_url=config.get("chat_url", "http://127.0.0.1:8080"),
            embedding_url=config.get("embedding_url", "http://127.0.0.1:8081"),
            timeout_seconds=float(config.get("timeout_seconds", 10.0)),
            runtime=config.get("runtime") or LlamaCppRuntime.from_application_layout(),
        ))

    def register(self, provider_id: str, factory: EngineFactory) -> None:
        if not provider_id or provider_id in self._factories:
            raise ValueError(f"Provider ID is blank or already registered: {provider_id!r}")
        self._factories[provider_id] = factory

    def create(self, provider_id: str, config: dict | None = None) -> InferenceEngine:
        try:
            factory = self._factories[provider_id]
        except KeyError as exc:
            available = ", ".join(sorted(self._factories))
            raise ValueError(f"Unknown inference provider {provider_id!r}. Available: {available}") from exc
        return factory(config or {})

    def available_providers(self) -> tuple[str, ...]:
        return tuple(sorted(self._factories))
