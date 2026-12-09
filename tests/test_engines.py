"""Tests for the provider abstraction and llama.cpp API adapter."""
from __future__ import annotations

import unittest
from io import BytesIO
from urllib.error import HTTPError
from types import SimpleNamespace
from unittest.mock import patch

from backend.core.engine_manager import EngineManager
from backend.engines.base import EngineError, EngineStatus, InferenceEngine
from backend.engines.llama_cpp import LlamaCppEngine
from backend.engines.registry import EngineRegistry


class DummyEngine(InferenceEngine):
    provider_id = "dummy"

    def status(self):
        return EngineStatus(self.provider_id, "ready")

    def chat(self, messages, *, temperature=0.2, max_tokens=1024):
        return "dummy response"

    def embed(self, texts):
        return [[1.0, 0.0] for _ in texts]


class EngineTests(unittest.TestCase):
    def test_registry_creates_default_provider(self):
        engine = EngineRegistry().create("llama_cpp")
        self.assertIsInstance(engine, LlamaCppEngine)

    def test_registry_rejects_unknown_provider(self):
        with self.assertRaisesRegex(ValueError, "Unknown inference provider"):
            EngineRegistry().create("not-installed")

    def test_registry_can_register_future_provider(self):
        registry = EngineRegistry()
        registry.register("dummy", lambda config: DummyEngine())
        self.assertIsInstance(registry.create("dummy"), DummyEngine)
        self.assertIn("dummy", registry.available_providers())

    def test_manager_can_switch_provider_without_changing_callers(self):
        registry = EngineRegistry()
        registry.register("dummy", lambda config: DummyEngine())
        manager = EngineManager(registry=registry)
        manager.select_provider("dummy")
        self.assertEqual(manager.engine.chat([{"role": "user", "content": "hi"}]), "dummy response")
        self.assertEqual(manager.provider_id, "dummy")

    def test_provider_rejects_non_loopback_endpoint(self):
        with self.assertRaisesRegex(ValueError, "loopback only"):
            LlamaCppEngine(chat_url="http://192.168.1.20:8080")

    def test_chat_response_is_extracted(self):
        engine = LlamaCppEngine()
        with patch.object(engine, "_request", return_value={
            "choices": [{"message": {"content": "The answer."}}]
        }) as request:
            answer = engine.chat([{"role": "user", "content": "Question?"}])
        self.assertEqual(answer, "The answer.")
        self.assertEqual(request.call_args.args[1], "/v1/chat/completions")
        self.assertEqual(request.call_args.args[2]["reasoning_effort"], "none")
        self.assertFalse(request.call_args.args[2]["stream"])

    def test_chat_rejects_empty_assistant_content(self):
        engine = LlamaCppEngine()
        with patch.object(engine, "_request", return_value={
            "choices": [{
                "message": {"content": "", "reasoning_content": "internal reasoning"},
                "finish_reason": "length",
            }]
        }):
            with self.assertRaisesRegex(
                EngineError,
                "empty assistant content.*finish_reason='length'.*reasoning content was present",
            ):
                engine.chat([{"role": "user", "content": "Question?"}])

    def test_http_error_includes_llama_cpp_response_body(self):
        engine = LlamaCppEngine()
        error = HTTPError(
            "http://127.0.0.1:8081/v1/embeddings",
            500,
            "Internal Server Error",
            {},
            BytesIO(b'{"error":"input exceeds context length"}'),
        )
        with patch("backend.engines.llama_cpp.urlopen", side_effect=error):
            with self.assertRaisesRegex(
                EngineError,
                "HTTP 500 Internal Server Error.*input exceeds context length",
            ):
                engine._request(engine.embedding_url, "/v1/embeddings", {"input": ["text"]})

    def test_count_tokens_uses_embedding_model_tokenizer(self):
        engine = LlamaCppEngine()
        with patch.object(engine, "_request", return_value={"tokens": [101, 202, 303]}) as request:
            self.assertEqual(engine.count_tokens("one two"), 3)
        self.assertEqual(request.call_args.args[0], engine.embedding_url)
        self.assertEqual(request.call_args.args[1], "/tokenize")
        self.assertEqual(request.call_args.args[2], {
            "content": "one two",
            "add_special": True,
        })

    def test_embedding_vectors_are_returned_in_input_order(self):
        engine = LlamaCppEngine()
        with patch.object(engine, "_request", return_value={"data": [
            {"index": 1, "embedding": [0.0, 1.0]},
            {"index": 0, "embedding": [1.0, 0.0]},
        ]}):
            vectors = engine.embed(["first", "second"])
        self.assertEqual(vectors, [[1.0, 0.0], [0.0, 1.0]])

    def test_embedding_rejects_non_finite_values(self):
        engine = LlamaCppEngine()
        with patch.object(engine, "_request", return_value={
            "data": [{"index": 0, "embedding": [float("nan")]}]
        }):
            with self.assertRaises(EngineError):
                engine.embed(["text"])

    def test_status_reports_partial_capabilities(self):
        engine = LlamaCppEngine()
        with patch.object(engine, "_healthy", side_effect=[True, False]):
            status = engine.status()
        self.assertEqual(status.state, "partial")
        self.assertEqual(status.capabilities, ("chat",))

    def test_managed_runtime_status_does_not_probe_ports_before_start(self):
        engine = LlamaCppEngine(runtime=SimpleNamespace(selected_backend=None))
        with patch.object(engine, "_healthy") as healthy:
            status = engine.status()
        self.assertEqual(status.state, "unavailable")
        healthy.assert_not_called()

    def test_empty_health_response_is_not_treated_as_ready(self):
        engine = LlamaCppEngine()
        with patch.object(engine, "_request", return_value={}):
            self.assertFalse(engine._healthy(engine.chat_url))

    def test_invalid_provider_switch_preserves_current_provider(self):
        registry = EngineRegistry()
        registry.register("dummy", lambda config: DummyEngine())
        manager = EngineManager(registry=registry)
        manager.select_provider("dummy")
        with self.assertRaises(ValueError):
            manager.select_provider("missing")
        self.assertEqual(manager.provider_id, "dummy")
        self.assertEqual(manager.engine.chat([{"role": "user", "content": "hi"}]), "dummy response")


if __name__ == "__main__":
    unittest.main()
