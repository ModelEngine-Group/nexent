# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Offline tests: no product, Docker, real mocks, or network required."""
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch
from urllib.error import HTTPError

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import suite_services as services


class ServiceTests(unittest.TestCase):
    def test_assets_do_not_accept_protocol_error(self):
        process = MagicMock()
        process.poll.return_value = None
        with patch.object(services, "build_opener") as factory, patch.object(services.time, "sleep"):
            factory.return_value.open.side_effect = HTTPError("http://localhost", 400, "bad", {}, None)
            with self.assertRaisesRegex(RuntimeError, "timed out"):
                services.wait_ready("http://localhost/health", process, timeout=0.01)

    def test_mcp_accepts_explicit_protocol_status(self):
        process = MagicMock()
        process.poll.return_value = None
        with patch.object(services, "build_opener") as factory:
            factory.return_value.open.side_effect = HTTPError("http://localhost", 406, "protocol", {}, None)
            services.wait_ready("http://localhost/mcp", process, accepted_statuses=(200, 406))

    def test_dead_service_is_not_ready(self):
        process = MagicMock()
        process.poll.return_value = 1
        with self.assertRaisesRegex(RuntimeError, "exited"):
            services.wait_ready("http://localhost/health", process)

    def test_missing_explicit_host_starts_nothing(self):
        with patch.object(services.subprocess, "Popen") as start:
            with self.assertRaisesRegex(RuntimeError, "explicitly"):
                with services.controlled_services(Path("."), Path("."), {}, True):
                    pass
            start.assert_not_called()

    def test_second_service_readiness_failure_cleans_both(self):
        with tempfile.TemporaryDirectory() as root:
            processes = [MagicMock(), MagicMock()]
            for process in processes:
                process.poll.return_value = None
            env = {"NEXENT_TEST_ASSETS_CONTAINER_HOST": "test-host"}
            with patch.object(services.subprocess, "Popen", side_effect=processes) as start, \
                 patch.object(services, "wait_ready", side_effect=[None, RuntimeError("not ready")]), \
                 patch.object(services, "free_port", side_effect=[10001, 10002]):
                with self.assertRaisesRegex(RuntimeError, "not ready"):
                    with services.controlled_services(Path(root), Path(root), env, True):
                        self.fail("must not run test after failed preparation")
                for process in processes:
                    process.terminate.assert_called_once()
                for call in start.call_args_list:
                    self.assertTrue(call.kwargs["stdout"].closed)
                self.assertTrue((Path(root) / "runtime").is_dir())

    def test_existing_listener_cannot_make_a_colliding_launch_ready(self):
        with tempfile.TemporaryDirectory() as root:
            processes = {port: MagicMock() for port in (10001, 10002, 10003)}
            for process in processes.values():
                process.poll.return_value = None
            logs = {}
            env = {"NEXENT_TEST_ASSETS_CONTAINER_HOST": "test-host"}

            def start(command, **kwargs):
                port = int(command[-1])
                log = logs[port] = kwargs["stdout"]
                if port != 10002:
                    log.write(f"INFO: Uvicorn running on http://0.0.0.0:{port} (Press CTRL+C to quit)\n")
                    log.flush()
                return processes[port]

            def finish_failed_bind(_delay):
                log = logs[10002]
                log.write("[Errno 10048] error while attempting to bind\n")
                log.flush()
                processes[10002].poll.return_value = 1

            with patch.object(services.subprocess, "Popen", side_effect=start), \
                 patch.object(services, "build_opener") as factory, \
                 patch.object(services.time, "sleep", side_effect=finish_failed_bind), \
                 patch.object(services, "free_port", side_effect=[10001, 10002, 10003]):
                # Any probe, including one sent to the old listener, would return HTTP 200.
                probe = factory.return_value.open
                probe.return_value.__enter__.return_value.status = 200
                with services.controlled_services(Path(root), Path(root), env, True):
                    self.assertEqual(env["NEXENT_TEST_MCP_URL"], "http://test-host:10003/mcp")
                self.assertEqual([call.args[0] for call in probe.call_args_list], [
                    "http://127.0.0.1:10001/health", "http://127.0.0.1:10003/mcp",
                ])
                self.assertIn("Errno 10048", (Path(root) / "logs/test-mcp.log").read_text(encoding="utf-8"))

    def test_stubborn_service_killed_and_other_service_still_cleaned(self):
        with tempfile.TemporaryDirectory() as root:
            processes = [MagicMock(), MagicMock()]
            for process in processes:
                process.poll.return_value = None
            processes[1].wait.side_effect = [subprocess.TimeoutExpired("server", 5), None]
            env = {"NEXENT_TEST_ASSETS_CONTAINER_HOST": "test-host"}
            with patch.object(services.subprocess, "Popen", side_effect=processes), \
                 patch.object(services, "wait_ready"), patch.object(services, "free_port", side_effect=[10001, 10002]):
                with services.controlled_services(Path(root), Path(root), env, True):
                    self.assertEqual(env["NEXENT_TEST_MCP_URL"], "http://test-host:10002/mcp")
                processes[1].kill.assert_called_once()
                processes[0].terminate.assert_called_once()

    def test_shutdown_error_does_not_leave_other_service_running(self):
        with tempfile.TemporaryDirectory() as root:
            processes = [MagicMock(), MagicMock()]
            for process in processes:
                process.poll.return_value = None
            processes[1].terminate.side_effect = OSError("failure")
            with patch.object(services.subprocess, "Popen", side_effect=processes) as start, \
                 patch.object(services, "wait_ready"), patch.object(services, "free_port", side_effect=[10001, 10002]):
                with self.assertRaisesRegex(RuntimeError, "shutdown failed"):
                    with services.controlled_services(Path(root), Path(root), {"NEXENT_TEST_ASSETS_CONTAINER_HOST": "test-host"}, True):
                        pass
                processes[0].terminate.assert_called_once()
                self.assertTrue(all(call.kwargs["stdout"].closed for call in start.call_args_list))


    def test_explicit_mcp_without_anchors_starts_owned_services(self):
        with tempfile.TemporaryDirectory() as root:
            processes = [MagicMock(), MagicMock()]
            for process in processes:
                process.poll.return_value = None
            env = {"NEXENT_TEST_ASSETS_CONTAINER_HOST": "test-host"}
            with patch.object(services.subprocess, "Popen", side_effect=processes) as start, \
                 patch.object(services, "wait_ready"), patch.object(services, "free_port", side_effect=[10001, 10002]):
                with self.assertRaisesRegex(ValueError, "test failure"):
                    with services.controlled_services(Path(root), Path(root), env, False, ["mcp-server"]):
                        self.assertEqual(start.call_count, 2)
                        self.assertEqual(env["NEXENT_TEST_MCP_URL"], "http://test-host:10002/mcp")
                        self.assertTrue(env["NEXENT_TEST_MCP_WIRE_LOG"].endswith("test-mcp-wire.jsonl"))
                        raise ValueError("test failure")
                for process in processes:
                    process.terminate.assert_called_once()
                    process.wait.assert_called_once()
                self.assertTrue(all(call.kwargs["stdout"].closed for call in start.call_args_list))

    def test_explicit_mcp_requires_host_without_starting_processes(self):
        with patch.object(services.subprocess, "Popen") as start:
            with self.assertRaisesRegex(RuntimeError, "explicitly"):
                with services.controlled_services(Path("."), Path("."), {}, False, ["mcp-server"]):
                    self.fail("missing host must block")
            start.assert_not_called()

    def test_no_anchors_or_services_starts_nothing(self):
        with patch.object(services.subprocess, "Popen") as start:
            with services.controlled_services(Path("."), Path("."), {}, False):
                pass
            start.assert_not_called()


if __name__ == "__main__":
    unittest.main()
