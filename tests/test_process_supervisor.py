"""Tests for local inference process supervision."""
from __future__ import annotations

import sys
import unittest

from backend.core.process_supervisor import (
    ProcessSupervisor,
    ProcessSupervisorError,
    ServerSpec,
)


class ProcessSupervisorTests(unittest.TestCase):
    def test_starts_and_stops_a_ready_child(self):
        supervisor = ProcessSupervisor(health_probe=lambda _url: True)
        spec = ServerSpec(
            name="chat",
            command=(sys.executable, "-c", "import time; time.sleep(30)"),
            health_url="http://127.0.0.1:18080/health",
            startup_timeout_seconds=2,
        )
        supervisor.start([spec])
        self.assertEqual(supervisor.status()["chat"]["state"], "ready")
        self.assertEqual(supervisor.running_names, ("chat",))
        supervisor.stop()
        self.assertEqual(supervisor.running_names, ())
        self.assertEqual(supervisor.status(), {})

    def test_readiness_timeout_stops_child(self):
        supervisor = ProcessSupervisor(
            health_probe=lambda _url: False,
            terminate_timeout_seconds=1,
        )
        spec = ServerSpec(
            name="chat",
            command=(sys.executable, "-c", "import time; time.sleep(30)"),
            health_url="http://127.0.0.1:18080/health",
            startup_timeout_seconds=0.05,
            poll_interval_seconds=0.01,
        )
        with self.assertRaisesRegex(ProcessSupervisorError, "did not become ready"):
            supervisor.start([spec])
        self.assertEqual(supervisor.running_names, ())
        self.assertEqual(supervisor.status(), {})

    def test_reports_child_that_exits_before_ready(self):
        supervisor = ProcessSupervisor(health_probe=lambda _url: False)
        spec = ServerSpec(
            name="chat",
            command=(sys.executable, "-c", "raise SystemExit(7)"),
            health_url="http://127.0.0.1:18080/health",
            startup_timeout_seconds=2,
            poll_interval_seconds=0.01,
        )
        with self.assertRaisesRegex(ProcessSupervisorError, "exit code 7"):
            supervisor.start([spec])

    def test_rejects_non_loopback_health_url(self):
        with self.assertRaisesRegex(ValueError, "loopback"):
            ServerSpec(
                name="chat",
                command=(sys.executable, "-c", "pass"),
                health_url="http://192.168.1.10:8080/health",
            )

    def test_rejects_duplicate_server_names(self):
        supervisor = ProcessSupervisor(health_probe=lambda _url: True)
        spec = ServerSpec(
            name="chat",
            command=(sys.executable, "-c", "import time; time.sleep(30)"),
            health_url="http://127.0.0.1:18080/health",
        )
        with self.assertRaisesRegex(ValueError, "unique"):
            supervisor.start([spec, spec])
        self.assertEqual(supervisor.running_names, ())


if __name__ == "__main__":
    unittest.main()
