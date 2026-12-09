"""llama.cpp provider using its OpenAI-compatible local HTTP endpoints."""
from __future__ import annotations

import json
import math
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse
from urllib.request import Request, urlopen

from backend.engines.base import EngineError, EngineStatus, InferenceEngine
from backend.engines.llama_cpp_runtime import LlamaCppRuntime


class LlamaCppEngine(InferenceEngine):
    provider_id = "llama_cpp"

    def __init__(
        self,
        chat_url: str = "http://127.0.0.1:8080",
        embedding_url: str = "http://127.0.0.1:8081",
        timeout_seconds: float = 10.0,
        runtime: LlamaCppRuntime | None = None,
    ) -> None:
        self.chat_url = self._validate_local_url(chat_url)
        self.embedding_url = self._validate_local_url(embedding_url)
        self.runtime = runtime
        if timeout_seconds <= 0:
            raise ValueError("timeout_seconds must be greater than zero.")
        self.timeout_seconds = timeout_seconds

    @staticmethod
    def _validate_local_url(value: str) -> str:
        parsed = urlparse(value)
        if parsed.scheme != "http" or parsed.hostname not in {"127.0.0.1", "localhost", "::1"}:
            raise ValueError("Inference endpoints must use HTTP on loopback only.")
        if not parsed.port:
            raise ValueError("Inference endpoint must include an explicit port.")
        if parsed.path not in {"", "/"} or parsed.query or parsed.fragment:
            raise ValueError("Inference endpoint must be a base URL without a path or query.")
        return value.rstrip("/")

    def start(self) -> None:
        if self.runtime is None:
            raise EngineError("No managed llama.cpp runtime is configured.")
        chat_url, embedding_url = self.runtime.start()
        self.chat_url = self._validate_local_url(chat_url)
        self.embedding_url = self._validate_local_url(embedding_url)

    def stop(self) -> None:
        if self.runtime is not None:
            self.runtime.stop()

    def close(self) -> None:
        self.stop()

    def _request(self, base_url: str, path: str, payload: dict | None = None) -> dict:
        data = None if payload is None else json.dumps(payload).encode("utf-8")
        request = Request(
            base_url + path,
            data=data,
            headers={"Accept": "application/json", "Content-Type": "application/json"},
            method="GET" if payload is None else "POST",
        )
        try:
            with urlopen(request, timeout=self.timeout_seconds) as response:
                result = json.loads(response.read().decode("utf-8"))
        except HTTPError as exc:
            # Preserve the server's response body: llama.cpp often explains
            # context/token limits, memory failures, or invalid input there.
            try:
                body = exc.read().decode("utf-8", errors="replace").strip()
            except OSError:
                body = ""
            detail = f": {body[:2000]}" if body else ""
            raise EngineError(
                f"llama.cpp request failed: HTTP {exc.code} {exc.reason}{detail}"
            ) from exc
        except (URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
            raise EngineError(f"llama.cpp request failed: {exc}") from exc
        if not isinstance(result, dict):
            raise EngineError("llama.cpp returned an unexpected response format.")
        return result

    def _healthy(self, base_url: str) -> bool:
        try:
            result = self._request(base_url, "/health")
            return result.get("status") in {"ok", "healthy"}
        except EngineError:
            return False

    def status(self) -> EngineStatus:
        if self.runtime is not None and self.runtime.selected_backend is None:
            return EngineStatus(
                self.provider_id,
                "unavailable",
                "The managed llama.cpp runtime has not been started.",
                (),
            )
        chat_ready = self._healthy(self.chat_url)
        embedding_ready = self._healthy(self.embedding_url)
        if chat_ready and embedding_ready:
            state, detail = "ready", "Generation and embedding endpoints are responding."
        elif chat_ready:
            state, detail = "partial", "Generation is ready; the embedding endpoint is unavailable."
        elif embedding_ready:
            state, detail = "partial", "Embeddings are ready; the generation endpoint is unavailable."
        else:
            state, detail = "unavailable", "The configured llama.cpp endpoints are not responding."
        capabilities = tuple(
            capability for capability, ready in (("chat", chat_ready), ("embeddings", embedding_ready)) if ready
        )
        return EngineStatus(self.provider_id, state, detail, capabilities)

    def chat(
        self,
        messages: list[dict[str, str]],
        *,
        temperature: float = 0.2,
        max_tokens: int = 1024,
    ) -> str:
        if not messages:
            raise ValueError("messages must contain at least one message.")
        if max_tokens < 1:
            raise ValueError("max_tokens must be at least 1.")
        for message in messages:
            if not isinstance(message, dict) or not isinstance(message.get("role"), str) or not isinstance(message.get("content"), str):
                raise ValueError("Each message must contain string role and content fields.")
        result = self._request(self.chat_url, "/v1/chat/completions", {
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "reasoning_effort": "none",
            "stream": False,
        })
        try:
            choice = result["choices"][0]
            message = choice["message"]
            content = message["content"]
        except (KeyError, IndexError, TypeError) as exc:
            raise EngineError("llama.cpp chat response did not contain a message.") from exc
        if not isinstance(content, str):
            raise EngineError("llama.cpp chat response content was not text.")
        if not content.strip():
            finish_reason = choice.get("finish_reason")
            reasoning_present = bool(message.get("reasoning_content"))
            detail = f"finish_reason={finish_reason!r}"
            if reasoning_present:
                detail += "; reasoning content was present but no assistant answer was returned"
            raise EngineError(f"llama.cpp returned empty assistant content ({detail}).")
        return content

    def count_tokens(self, text: str) -> int:
        """Count text with the embedding model tokenizer, including a special token."""
        if not isinstance(text, str) or not text.strip():
            raise ValueError("text must be a non-blank string.")
        result = self._request(self.embedding_url, "/tokenize", {
            "content": text,
            "add_special": True,
        })
        tokens = result.get("tokens")
        if not isinstance(tokens, list):
            raise EngineError("llama.cpp tokenizer response did not contain a token list.")
        return len(tokens)

    def embed(self, texts: list[str]) -> list[list[float]]:
        if not texts or any(not isinstance(item, str) or not item.strip() for item in texts):
            raise ValueError("texts must be a non-empty list of non-blank strings.")
        result = self._request(self.embedding_url, "/v1/embeddings", {
            "input": texts,
            "encoding_format": "float",
        })
        try:
            items = sorted(result["data"], key=lambda item: item["index"])
            vectors = [item["embedding"] for item in items]
        except (KeyError, TypeError) as exc:
            raise EngineError("llama.cpp embedding response had an invalid structure.") from exc
        if len(vectors) != len(texts):
            raise EngineError("llama.cpp returned a different number of vectors than inputs.")
        dimensions = None
        normalized: list[list[float]] = []
        for vector in vectors:
            if not isinstance(vector, list) or not vector:
                raise EngineError("llama.cpp returned an empty or invalid embedding vector.")
            converted = [float(value) for value in vector]
            if not all(math.isfinite(value) for value in converted):
                raise EngineError("llama.cpp returned a non-finite embedding value.")
            if dimensions is None:
                dimensions = len(converted)
            elif len(converted) != dimensions:
                raise EngineError("llama.cpp returned vectors with inconsistent dimensions.")
            normalized.append(converted)
        return normalized
