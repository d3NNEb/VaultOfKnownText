"""Tests for the llama.cpp runtime command construction and lifecycle."""
from __future__ import annotations

from pathlib import Path
import tempfile
import unittest

from backend.engines.llama_cpp_runtime import LlamaCppRuntime, LlamaCppRuntimeError


class FakeSupervisor:
    def __init__(self):
        self.specs = []
        self.stopped = False
        self.running_names = ()

    def start(self, specs):
        self.specs = list(specs)
        self.running_names = tuple(spec.name for spec in specs)

    def status(self):
        return {spec.name: {"state": "ready"} for spec in self.specs}

    def stop(self):
        self.stopped = True
        self.running_names = ()


class LlamaCppRuntimeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)
        self.executable = root / "llama-server.exe"
        self.generation = root / "answer.gguf"
        self.embedding = root / "embedding.gguf"
        for path in (self.executable, self.generation, self.embedding):
            path.write_bytes(b"test")
        self.supervisor = FakeSupervisor()
        self.runtime = LlamaCppRuntime(
            self.executable,
            self.generation,
            self.embedding,
            supervisor=self.supervisor,
        )

    def tearDown(self):
        self.runtime.stop()
        self.temp.cleanup()

    def test_starts_two_loopback_servers_with_expected_modes(self):
        chat_url, embedding_url = self.runtime.start()
        self.assertTrue(chat_url.startswith("http://127.0.0.1:"))
        self.assertTrue(embedding_url.startswith("http://127.0.0.1:"))
        self.assertNotEqual(chat_url, embedding_url)
        self.assertEqual([spec.name for spec in self.supervisor.specs], ["generation", "embeddings"])

        chat_args = self.supervisor.specs[0].command
        embedding_args = self.supervisor.specs[1].command
        self.assertIn("--model", chat_args)
        self.assertIn("--ctx-size", chat_args)
        self.assertIn("--n-gpu-layers", chat_args)
        self.assertIn("all", chat_args)
        self.assertNotIn("--embedding", chat_args)
        self.assertIn("--embedding", embedding_args)
        self.assertIn("--n-gpu-layers", embedding_args)
        self.assertIn("all", embedding_args)
        for spec in self.supervisor.specs:
            self.assertIn("--host", spec.command)
            self.assertIn("127.0.0.1", spec.command)
            self.assertIn("/health", spec.health_url)

    def test_status_delegates_to_supervisor(self):
        self.runtime.start()
        self.assertEqual(set(self.runtime.status()), {"generation", "embeddings"})

    def test_stop_stops_supervisor_and_clears_endpoints(self):
        self.runtime.start()
        self.runtime.stop()
        self.assertTrue(self.supervisor.stopped)
        self.assertIsNone(self.runtime.chat_url)
        self.assertIsNone(self.runtime.embedding_url)

    def test_missing_runtime_artifact_fails_before_spawning(self):
        missing = self.runtime.executable.with_name("missing.exe")
        runtime = LlamaCppRuntime(missing, self.generation, self.embedding, supervisor=self.supervisor)
        with self.assertRaisesRegex(LlamaCppRuntimeError, "executable is missing"):
            runtime.start()
        self.assertEqual(self.supervisor.specs, [])


if __name__ == "__main__":
    unittest.main()
