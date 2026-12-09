"""Stable provider contract used by retrieval and answer-generation code."""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field


class EngineError(RuntimeError):
    """Raised when an inference provider cannot complete an operation."""


@dataclass(frozen=True)
class EngineStatus:
    provider_id: str
    state: str
    detail: str = ""
    capabilities: tuple[str, ...] = field(default_factory=tuple)


class InferenceEngine(ABC):
    """Provider-neutral API. Add a new provider without changing RAG code."""

    provider_id: str

    def start(self) -> None:
        """Start provider-owned local services when the provider needs them."""

    def stop(self) -> None:
        """Stop provider-owned local services without discarding configuration."""

    @abstractmethod
    def status(self) -> EngineStatus:
        """Return current provider readiness without starting a model."""

    @abstractmethod
    def chat(
        self,
        messages: list[dict[str, str]],
        *,
        temperature: float = 0.2,
        max_tokens: int = 1024,
    ) -> str:
        """Generate a response from role/content messages."""

    @abstractmethod
    def embed(self, texts: list[str]) -> list[list[float]]:
        """Return one embedding vector per input text, in input order."""

    def count_tokens(self, text: str) -> int | None:
        """Return the provider model token count when supported, otherwise None."""
        return None

    def close(self) -> None:
        """Release provider resources. Providers without resources may do nothing."""
