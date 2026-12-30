# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Offline tests for the isolated Ops monitoring runtime selection and lifecycle."""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

AUTOMATION = Path(__file__).resolve().parents[2] / "automation"
TOOLS = Path(__file__).resolve().parents[1]
for entry in (TOOLS, AUTOMATION):
    if str(entry) not in sys.path:
        sys.path.insert(0, str(entry))

from shared import ops_monitoring_runtime as runtime_module  # noqa: E402
from shared.ops_monitoring_runtime import (  # noqa: E402
    OPS_MONITORING_CASE_IDS,
    OpsMonitoringRuntime,
    OpsMonitoringRuntimeError,
    eligible_monitoring_cases,
    load_ops_monitoring_connection,
    monitoring_block_rows,
    requires_ops_monitoring_runtime,
)
import run_cases  # noqa: E402


class Result:
    def __init__(self, returncode: int = 0, stdout: str = "", stderr: str = ""):
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


def _make_fake_run(commands: list[list[str]]):
    def fake_run(command, *, env=None, timeout=None):
        commands.append(list(command))
        if len(command) >= 3 and command[1] == "inspect":
            if "pg" in command[2]:
                ports = {"5432/tcp": [{"HostIp": "127.0.0.1", "HostPort": "32768"}]}
            else:
                ports = {"9200/tcp": [{"HostIp": "127.0.0.1", "HostPort": "32769"}]}
            return Result(0, json.dumps(ports))
        if len(command) >= 3 and command[2] == "ls":
            kind = command[1]
            # Docker rejects "-a" on network/volume ls; the fake mirrors the real
            # CLI so a regression that reintroduces "-a" fails the cleanup tests.
            if kind in ("network", "volume") and "-a" in command:
                return Result(1, "", f"unknown flag: -a for {kind}")
            identifiers = {"container": "cid-1", "network": "nid-1", "volume": "vid-1\nvid-2"}[kind]
            return Result(0, identifiers)
        return Result(0)

    return fake_run


class SelectionTests(unittest.TestCase):
    def test_unrelated_cases_never_require_the_runtime(self):
        self.assertFalse(requires_ops_monitoring_runtime([{"case_id": "OTHER-D3-001"}]))
        self.assertEqual(eligible_monitoring_cases([{"case_id": "OTHER-D3-001"}]), [])

    def test_any_monitoring_case_requires_the_runtime(self):
        for case_id in OPS_MONITORING_CASE_IDS:
            self.assertTrue(requires_ops_monitoring_runtime([{"case_id": case_id}]))

    def test_all_three_monitoring_cases_share_one_eligibility_set(self):
        records = [{"case_id": case_id, "status": "active", "execution": {"implementations": []}}
                   for case_id in sorted(OPS_MONITORING_CASE_IDS)]
        self.assertEqual({r["case_id"] for r in eligible_monitoring_cases(records)}, set(OPS_MONITORING_CASE_IDS))

    def test_already_blocked_or_inert_monitoring_cases_do_not_trigger_startup(self):
        active = {"case_id": "OPS-AGENT-FACTS-D3-001", "status": "active", "execution": {"implementations": []}}
        self.assertEqual(eligible_monitoring_cases([active], blocked={"OPS-AGENT-FACTS-D3-001"}), [])
        self.assertEqual(eligible_monitoring_cases([{"case_id": "OPS-AGENT-FACTS-D3-001",
                                                     "status": "retired",
                                                     "execution": {"implementations": []}}]), [])
        self.assertEqual(eligible_monitoring_cases([{"case_id": "OPS-AGENT-FACTS-D3-001",
                                                     "status": "active"}]), [])

    def test_block_rows_cover_only_monitoring_cases(self):
        records = [{"case_id": case_id} for case_id in
                   (*sorted(OPS_MONITORING_CASE_IDS), "OTHER-D3-001")]
        self.assertEqual(set(monitoring_block_rows(records, "down")), set(OPS_MONITORING_CASE_IDS))

    def test_connection_absent_without_isolated_flag(self):
        with tempfile.TemporaryDirectory() as temporary:
            config = Path(temporary) / "config"
            config.mkdir()
            for name in ("daily.env", "secrets.env"):
                (config / name).write_text("", encoding="utf-8")
            (config / "environment.yaml").write_text("{}", encoding="utf-8")
            with patch.dict(os.environ, {}, clear=True):
                self.assertIsNone(load_ops_monitoring_connection())


class EnvironmentGuardTests(unittest.TestCase):
    def _home(self, root: Path, daily: str) -> Path:
        home = root / "home"
        (home / "config").mkdir(parents=True)
        (home / "config/daily.env").write_text(daily, encoding="utf-8")
        (home / "config/secrets.env").write_text("", encoding="utf-8")
        (home / "config/environment.yaml").write_text("{}", encoding="utf-8")
        return home

    def test_process_injection_survives_stale_daily_env(self):
        with tempfile.TemporaryDirectory() as temporary:
            home = self._home(Path(temporary), (
                "OPS_MONITORING_TEST_POSTGRES_HOST=192.0.2.1\n"
                "OPS_MONITORING_TEST_POSTGRES_PORT=9999\n"
                "OPS_MONITORING_TEST_POSTGRES_PASSWORD=stale-secret\n"
                "OPS_MONITORING_TEST_ISOLATED=0\n"
            ))
            fresh = {
                "OPS_MONITORING_TEST_POSTGRES_HOST": "127.0.0.1",
                "OPS_MONITORING_TEST_POSTGRES_PORT": "54321",
                "OPS_MONITORING_TEST_POSTGRES_PASSWORD": "runtime-secret",
                "OPS_MONITORING_TEST_ISOLATED": "1",
            }
            with patch.dict(os.environ, fresh, clear=True):
                env = run_cases.machine_environment(home, home)
            self.assertEqual(env["OPS_MONITORING_TEST_POSTGRES_HOST"], "127.0.0.1")
            self.assertEqual(env["OPS_MONITORING_TEST_POSTGRES_PORT"], "54321")
            self.assertEqual(env["OPS_MONITORING_TEST_POSTGRES_PASSWORD"], "runtime-secret")
            self.assertEqual(env["OPS_MONITORING_TEST_ISOLATED"], "1")

    def test_machine_config_remains_available_without_process_injection(self):
        with tempfile.TemporaryDirectory() as temporary:
            home = self._home(Path(temporary), "OPS_MONITORING_TEST_ISOLATED=1\n"
                                                "OPS_MONITORING_TEST_POSTGRES_HOST=192.0.2.1\n")
            with patch.dict(os.environ, {}, clear=True):
                env = run_cases.machine_environment(home, home)
            self.assertEqual(env["OPS_MONITORING_TEST_ISOLATED"], "1")
            self.assertEqual(env["OPS_MONITORING_TEST_POSTGRES_HOST"], "192.0.2.1")


class RuntimeLifecycleTests(unittest.TestCase):
    def _runtime(self, root: Path):
        record_dir = root / "records"
        return OpsMonitoringRuntime(Path("/repo"), record_dir=record_dir), record_dir

    def test_successful_start_injects_isolated_environment_without_logging_password(self):
        with tempfile.TemporaryDirectory() as temporary:
            runtime, record_dir = self._runtime(Path(temporary))
            commands: list[list[str]] = []
            patchers = [
                patch.object(runtime, "_run", _make_fake_run(commands)),
                patch.object(runtime, "_elasticsearch_health_ok", return_value=True),
                patch.object(runtime, "_es_json", side_effect=([], {"index_templates": []})),
                patch.object(runtime, "_prepare_ops_database", return_value=None),
            ]
            for p in patchers:
                p.start()
            try:
                env = runtime.start()
                base_env = {"EXISTING": "value"}
                for case_id in OPS_MONITORING_CASE_IDS:
                    self.assertEqual(runtime.case_environment(case_id, base_env), {**base_env, **env})
                self.assertEqual(
                    runtime.case_environment("OTHER-D5-001", base_env),
                    {"EXISTING": "value"},
                )
                self.assertEqual(base_env, {"EXISTING": "value"})
                with patch.dict(os.environ, env, clear=True):
                    self.assertEqual(load_ops_monitoring_connection().batch_label, runtime.label)
                cleaned = runtime.cleanup()
            finally:
                for p in reversed(patchers):
                    p.stop()
            self.assertTrue(cleaned)
            self.assertEqual(env["OPS_MONITORING_TEST_ISOLATED"], "1")
            self.assertEqual(env["OPS_MONITORING_TEST_POSTGRES_HOST"], "127.0.0.1")
            self.assertEqual(env["OPS_MONITORING_TEST_ES_HOST"], "http://127.0.0.1:32769")
            self.assertEqual(env["OPS_MONITORING_TEST_POSTGRES_DB"], "nexent_ops")
            record = json.loads((record_dir / "prepare-record.json").read_text(encoding="utf-8"))
            self.assertNotIn(runtime.postgres_password, json.dumps(record))
            cleanup_record = json.loads((record_dir / "cleanup-record.json").read_text(encoding="utf-8"))
            self.assertNotIn(runtime.postgres_password, json.dumps(cleanup_record))

    def test_verify_namespace_tolerates_absent_index_template(self):
        from urllib import error as urlerror

        with tempfile.TemporaryDirectory() as temporary:
            runtime, _ = self._runtime(Path(temporary))
            runtime.es_port = 32769

            class Response:
                def __enter__(self):
                    return self

                def __exit__(self, *args):
                    return False

                def read(self):
                    return b"[]"

            def urlopen(url, timeout=5):
                if "_index_template" in url:
                    raise urlerror.HTTPError(url, 404, "Not Found", None, None)
                return Response()

            with patch.object(runtime_module.urllib.request, "urlopen", side_effect=urlopen):
                runtime._verify_monitoring_namespace_empty()

    def test_cleanup_uses_resource_specific_remove_subcommands(self):
        with tempfile.TemporaryDirectory() as temporary:
            runtime, _ = self._runtime(Path(temporary))
            commands: list[list[str]] = []
            with patch.object(runtime, "_run", _make_fake_run(commands)):
                cleaned = runtime.cleanup()
            self.assertTrue(cleaned)
            self.assertIn(["docker", "rm", "-f", "cid-1"], commands)
            self.assertIn(["docker", "network", "rm", "nid-1"], commands)
            self.assertIn(["docker", "volume", "rm", "vid-1"], commands)
            self.assertIn(["docker", "volume", "rm", "vid-2"], commands)
            self.assertNotIn(["docker", "rm", "nid-1"], commands)
            self.assertNotIn(["docker", "rm", "vid-1"], commands)

    def test_migration_failure_does_not_set_isolated_flag_and_cleans_up(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            runtime, record_dir = self._runtime(root)
            commands: list[list[str]] = []
            patchers = [
                patch.object(runtime, "_run", _make_fake_run(commands)),
                patch.object(runtime, "_elasticsearch_health_ok", return_value=True),
                patch.object(runtime, "_es_json", side_effect=([], {"index_templates": []})),
                patch.object(runtime, "_prepare_ops_database",
                             side_effect=OpsMonitoringRuntimeError("migration failed")),
            ]
            for p in patchers:
                p.start()
            try:
                with self.assertRaises(OpsMonitoringRuntimeError):
                    runtime.start()
                self.assertNotIn("OPS_MONITORING_TEST_ISOLATED", runtime.environment())
            finally:
                cleaned = runtime.cleanup()
                for p in reversed(patchers):
                    p.stop()
            self.assertTrue(cleaned)
            removal = [c for c in commands if c[0] == "docker" and c[1] in ("rm", "remove")]
            self.assertTrue(any(c[1:3] == ["container", "ls"] for c in commands))
            self.assertTrue(removal, "cleanup must remove labelled resources")

    def test_postgres_not_ready_reclaims_created_resources(self):
        with tempfile.TemporaryDirectory() as temporary:
            runtime, record_dir = self._runtime(Path(temporary))
            commands: list[list[str]] = []
            patchers = [
                patch.object(runtime, "_run", _make_fake_run(commands)),
                patch.object(runtime, "_elasticsearch_health_ok", return_value=True),
                patch.object(runtime, "_wait_postgres", side_effect=OpsMonitoringRuntimeError("never ready")),
            ]
            for p in patchers:
                p.start()
            try:
                with self.assertRaises(OpsMonitoringRuntimeError):
                    runtime.start()
            finally:
                cleaned = runtime.cleanup()
                for p in reversed(patchers):
                    p.stop()
            self.assertTrue(cleaned)
            label_filters = [command for command in commands
                             if command[1:3] == ["network", "ls"] or command[1:3] == ["container", "ls"]
                             or command[1:3] == ["volume", "ls"]]
            self.assertTrue(label_filters, "cleanup must list resources to remove")
            self.assertTrue(all(command[command.index("--filter") + 1].startswith("label=")
                                for command in label_filters),
                            "cleanup must scope removal by the batch label, never a broad name")

    def test_elasticsearch_not_ready_reclaims_created_resources(self):
        with tempfile.TemporaryDirectory() as temporary:
            runtime, record_dir = self._runtime(Path(temporary))
            commands: list[list[str]] = []
            patchers = [
                patch.object(runtime, "_run", _make_fake_run(commands)),
                patch.object(runtime, "_wait_elasticsearch",
                             side_effect=OpsMonitoringRuntimeError("never ready")),
            ]
            for p in patchers:
                p.start()
            try:
                with self.assertRaises(OpsMonitoringRuntimeError):
                    runtime.start()
            finally:
                cleaned = runtime.cleanup()
                for p in reversed(patchers):
                    p.stop()
            self.assertTrue(cleaned)

    def test_keyboard_interrupt_still_cleans_up(self):
        with tempfile.TemporaryDirectory() as temporary:
            runtime, record_dir = self._runtime(Path(temporary))
            commands: list[list[str]] = []
            patchers = [
                patch.object(runtime, "_run", _make_fake_run(commands)),
                patch.object(runtime, "_wait_postgres", side_effect=KeyboardInterrupt),
            ]
            for p in patchers:
                p.start()
            try:
                with self.assertRaises(KeyboardInterrupt):
                    runtime.start()
            finally:
                cleaned = runtime.cleanup()
                for p in reversed(patchers):
                    p.stop()
            self.assertTrue(cleaned)


class RunnerIntegrationTests(unittest.TestCase):
    def test_targeted_monitoring_d3_and_d5_share_disposable_postgres(self):
        import deployment_exceptions

        d3 = "OPS-MODEL-MONITORING-D3-001"
        d5 = "OPS-MODEL-MONITORING-D5-001"
        records = [{"case_id": case_id, "stage": stage, "status": "active", "execution": {"test": True}}
                   for case_id, stage in ((d3, "D3"), (d5, "D5"))]
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            repo, home = root / "repo", root / "home"
            runtime = OpsMonitoringRuntime(repo)
            runtime.postgres_port, runtime.es_port = 32768, 32769
            runtime._isolated = True
            machine_env = {runtime_module.ENV_ISOLATED: "1", runtime_module.ENV_POSTGRES_PORT: "54321"}
            with patch.object(sys, "argv", ["run_cases.py", d3, d5, "--test-home", str(home)]), \
                    patch.object(run_cases, "repository_root", return_value=repo), \
                    patch.object(run_cases, "inspect", return_value=([], {"cases": records})), \
                    patch.object(run_cases, "machine_environment", return_value=machine_env), \
                    patch.object(deployment_exceptions, "catalog", return_value={"cases": {}}), \
                    patch.object(run_cases, "_ensure_ops_monitoring_runtime", return_value=(runtime, None)), \
                    patch.object(runtime, "cleanup", return_value=True), \
                    patch.object(run_cases, "run_one", return_value=(d3, "PASS", home)) as run_one:
                self.assertEqual(run_cases.main(), 0)
            self.assertEqual(run_one.call_args_list[0].args[3][runtime_module.ENV_POSTGRES_PORT], "32768")
            self.assertEqual(run_one.call_args_list[1].args[3][runtime_module.ENV_POSTGRES_PORT], "32768")
            self.assertEqual(machine_env[runtime_module.ENV_POSTGRES_PORT], "54321")

    def test_targeted_runner_skips_runtime_for_unrelated_cases(self):
        from shared import ops_monitoring_runtime as module

        with tempfile.TemporaryDirectory() as temporary:
            repo = Path(temporary) / "repo"
            home = Path(temporary) / "home"
            runtime, error = run_cases._ensure_ops_monitoring_runtime(
                module, repo, home, ["UNRELATED-D3-001"])
            self.assertIsNone(runtime)
            self.assertIsNone(error)

    def test_suite_startup_failure_blocks_only_monitoring_cases(self):
        import suite

        with tempfile.TemporaryDirectory() as temporary:
            repo = Path(temporary)
            directory = Path(temporary) / "batch"
            records = [
                {"case_id": case_id, "status": "active", "execution": {"implementations": []}}
                for case_id in (*sorted(OPS_MONITORING_CASE_IDS), "OTHER-D3-001")
            ]
            with patch.object(OpsMonitoringRuntime, "start", side_effect=RuntimeError("docker down")), \
                    patch.object(OpsMonitoringRuntime, "cleanup", return_value=True):
                blocked: dict = {}
                result = suite._ensure_ops_monitoring_runtime(repo, records, blocked, directory)
            self.assertIsNone(result)
            self.assertEqual(set(blocked), set(OPS_MONITORING_CASE_IDS))
            self.assertNotIn("OTHER-D3-001", blocked)
            self.assertTrue((directory / "d0/ops-monitoring-runtime.json").is_file())

    def test_suite_startup_interrupt_is_re_raised_after_cleanup(self):
        import suite

        with tempfile.TemporaryDirectory() as temporary:
            repo = Path(temporary)
            directory = Path(temporary) / "batch"
            records = [{"case_id": case_id, "status": "active", "execution": {"implementations": []}}
                       for case_id in OPS_MONITORING_CASE_IDS]
            cleaned = []
            with patch.object(OpsMonitoringRuntime, "start", side_effect=KeyboardInterrupt), \
                    patch.object(OpsMonitoringRuntime, "cleanup",
                                 side_effect=lambda: cleaned.append(True) or True):
                blocked: dict = {}
                with self.assertRaises(KeyboardInterrupt):
                    suite._ensure_ops_monitoring_runtime(repo, records, blocked, directory)
            self.assertTrue(cleaned, "interrupt must reclaim batch resources before propagating")
            self.assertEqual(blocked, {}, "interrupt must not be recorded as a dependency block")
            self.assertFalse((directory / "d0/ops-monitoring-runtime.json").exists())

    def test_targeted_runner_sigterm_during_startup_cleans_up_and_restores_handler(self):
        import signal
        import deployment_exceptions
        from shared import ops_monitoring_runtime as module

        case_id = "OPS-MODEL-MONITORING-D3-001"
        records = [{"case_id": case_id, "stage": "D3", "status": "active", "execution": {"test": True}}]
        previous_handler = signal.getsignal(signal.SIGTERM)
        with tempfile.TemporaryDirectory() as temporary:
            repo = Path(temporary) / "repo"
            home = Path(temporary) / "home"
            with patch.object(sys, "argv", ["run_cases.py", case_id, "--test-home", str(home)]), \
                    patch.object(run_cases, "repository_root", return_value=repo), \
                    patch.object(run_cases, "inspect", return_value=([], {"cases": records})), \
                    patch.object(run_cases, "machine_environment", return_value={}), \
                    patch.object(deployment_exceptions, "catalog", return_value={"cases": {}}), \
                    patch.object(module.OpsMonitoringRuntime, "start",
                                 side_effect=lambda: signal.getsignal(signal.SIGTERM)(signal.SIGTERM, None)), \
                    patch.object(module.OpsMonitoringRuntime, "cleanup", return_value=True) as cleanup:
                with self.assertRaises(KeyboardInterrupt):
                    run_cases.main()
            cleanup.assert_called_once_with()
        self.assertIs(signal.getsignal(signal.SIGTERM), previous_handler)


class MigrationHelperTests(unittest.TestCase):
    def test_configured_host_client_uses_the_published_port_without_docker(self):
        runtime = OpsMonitoringRuntime(Path("/repo"))
        runtime.postgres_port, runtime.es_port = 32768, 32769
        script = runtime.repo / "deploy/common/run-ops-sql-migrations.sh"
        env = {"NEXENT_TEST_PSQL_DIR": "configured", "PATH": "system", "POSTGRES_PORT": "32768"}
        with patch.object(runtime_module.shutil, "which", return_value="executable") as lookup:
            command, child_env = runtime_module.ops_sql_command(runtime.connection(), script, env, "--wait")
        expected_path = os.pathsep.join(["configured", "system"])
        lookup.assert_any_call("psql", path=expected_path)
        self.assertEqual(command, ["bash", str(script), "--wait"])
        self.assertEqual(child_env["PATH"], expected_path)
        self.assertEqual(child_env["POSTGRES_PORT"], "32768")
        self.assertEqual(env["PATH"], "system")

    def test_fallback_reaches_postgres_by_container_on_batch_network(self):
        from shared import ops_monitoring_runtime as module

        with tempfile.TemporaryDirectory() as temporary:
            repo = Path(temporary)
            script = repo / "deploy/common/run-ops-sql-migrations.sh"
            script.parent.mkdir(parents=True)
            script.write_text("#!/usr/bin/env bash\n", encoding="utf-8")
            connection = module.OpsMonitoringConnection(
                postgres_host="127.0.0.1", postgres_port=32768, postgres_db="nexent_ops",
                postgres_user="postgres", postgres_password="secret", es_host="http://127.0.0.1:32769",
                postgres_container="nexent-ops-mt-pg-abc", docker_network="nexent-ops-mt-net-abc",
                batch_label=f"{module.LABEL_KEY}=abc",
            )
            calls = []
            with patch.object(module.shutil, "which", return_value=None), \
                    patch.object(module.subprocess, "run",
                                 side_effect=lambda command, **kwargs: calls.append((command, kwargs)) or Result(0)):
                module.migrate_ops_database(connection, "ops_temp", repo=repo)
            self.assertEqual(len(calls), 1)
            command, kwargs = calls[0]
            self.assertEqual(command[:3], ["docker", "run", "--rm"])
            self.assertEqual(kwargs["timeout"], 180)
            self.assertEqual(command[command.index("--network") + 1], "nexent-ops-mt-net-abc")
            self.assertEqual(command[command.index("--label") + 1], connection.batch_label)
            self.assertEqual(command[-1], "/repo/deploy/common/run-ops-sql-migrations.sh")
            self.assertEqual(command[-3], module.DEFAULT_POSTGRES_IMAGE)
            self.assertNotIn("secret", " ".join(command))
            self.assertNotIn("host.docker.internal", command)
            self.assertEqual(kwargs["env"]["POSTGRES_HOST"], "nexent-ops-mt-pg-abc")
            self.assertEqual(kwargs["env"]["POSTGRES_PORT"], "5432")
            self.assertEqual(kwargs["env"]["NEXENT_POSTGRES_PASSWORD"], "secret")

    def test_migration_timeout_reports_phase_without_exposing_credentials(self):
        repo = Path(__file__).resolve().parents[4]
        runtime = OpsMonitoringRuntime(repo)
        runtime.postgres_port, runtime.es_port = 32768, 32769
        for host_psql, phase in ((True, "host"), (False, "container")):
            with self.subTest(phase=phase), patch.object(runtime_module.shutil, "which", return_value=host_psql), \
                    patch.object(runtime_module.subprocess, "run", side_effect=subprocess.TimeoutExpired(
                        ["bash"], 3, stderr=f"cannot connect: {runtime.postgres_password}".encode()
                    )):
                with self.assertRaisesRegex(OpsMonitoringRuntimeError, f"{phase}.*3s") as raised:
                    runtime_module.migrate_ops_database(runtime.connection(), "ops_temp", repo=repo, timeout=3)
                self.assertNotIn(runtime.postgres_password, str(raised.exception))

    def test_docker_launcher_preserves_omitted_defaults_and_limited_role(self):
        runtime = OpsMonitoringRuntime(Path("/repo"), postgres_image="local/pg:15")
        runtime.postgres_port, runtime.es_port = 32768, 32769
        runtime._isolated = True
        env = {
            "POSTGRES_USER": "limited", "NEXENT_POSTGRES_PASSWORD": "private",
            "POSTGRES_DB": "business", "OPS_MONITORING_ENABLED": "false",
        }
        with patch.object(runtime_module.shutil, "which", return_value=None), \
                patch.dict(os.environ, runtime.environment(), clear=True):
            command, child_env = runtime_module.ops_sql_command(
                load_ops_monitoring_connection(), runtime.repo / "deploy/common/start-ops.sh", env,
                "bash", "-c", "echo OPS_READY",
            )
        self.assertIn("local/pg:15", command)
        self.assertNotIn("OPS_POSTGRES_DB", command)
        self.assertIn("OPS_MONITORING_ENABLED", command)
        self.assertEqual(child_env["POSTGRES_USER"], "limited")
        self.assertEqual(child_env["NEXENT_POSTGRES_PASSWORD"], "private")
        self.assertNotIn("private", " ".join(command))
        self.assertEqual(command[-4:], ["/repo/deploy/common/start-ops.sh", "bash", "-c", "echo OPS_READY"])


if __name__ == "__main__":
    unittest.main()
