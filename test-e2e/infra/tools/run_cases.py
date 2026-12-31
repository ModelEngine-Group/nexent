# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Run selected formal cases from the repository with machine-local assets.

This is a targeted developer runner, not the Ubuntu deployment/scheduling
controller. Results and logs stay under NEXENT_TEST_HOME.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import time
from xml.etree import ElementTree

if __name__ == "__main__" and any(arg == "--test-home" or arg.startswith("--test-home=") for arg in sys.argv[1:]):
    from launch_runtime import selected_python

    try:
        runtime = selected_python(["run", *sys.argv[1:]], Path(sys.executable))
    except FileNotFoundError as exc:
        print(str(exc), file=sys.stderr)
        raise SystemExit(2) from None
    if runtime is not None:
        command = [str(runtime), str(Path(__file__).resolve()), *sys.argv[1:]]
        if os.name != "nt":
            os.execv(command[0], command)
        raise SystemExit(subprocess.call(command))

import yaml

from test_asset_lib import repository_root
from validate_execution import inspect
from coverage_support import frontend_arguments, python_arguments, python_report
from acceptance_integrity import execution_report
from suite_runtime import CommandTimeoutCleanupError, logged


ENV_LINE = re.compile(r"^(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)=(.*)$")
MEMORY_ENV_KEYS = frozenset({"NEXENT_EXTERNAL_MEMORY_PLUGIN", "NEXENT_EXTERNAL_MEMORY_ENDPOINT",
                             "NEXENT_EXTERNAL_MEMORY_API_KEY"})
OPS_MONITORING_ENV_PREFIX = "OPS_MONITORING_TEST_"


def machine_environment(home: Path, repo: Path) -> dict[str, str]:
    env = dict(os.environ)
    password_keys = set()
    users_path = home / "config/users.yaml"
    if users_path.is_file():
        users = (yaml.safe_load(users_path.read_text(encoding="utf-8")) or {}).get("users") or []
        password_keys = {
            str(record["password_env_key"])
            for record in users
            if isinstance(record, dict) and record.get("password_env_key")
        }
    password_overrides = {key: env[key] for key in password_keys if env.get(key)}
    memory_sources = {key: "process environment" for key in MEMORY_ENV_KEYS if env.get(key)}
    for filename in ("daily.env", "secrets.env", "memory-mock.env"):
        path = home / "config" / filename
        if not path.is_file():
            if filename == "memory-mock.env":
                continue
            raise ValueError(f"Required machine-local config is missing: {path}")
        for number, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            match = ENV_LINE.fullmatch(line)
            if not match:
                raise ValueError(f"{path}:{number}: expected NAME=value")
            key, value = match.groups()
            # Per-batch parameters injected by the isolated Ops monitoring
            # runtime belong to the current run only; a stale value persisted in
            # machine config must never override the parent process injection.
            if key.startswith(OPS_MONITORING_ENV_PREFIX) and key in os.environ:
                continue
            # Export only the registered provider settings, not mock control
            # ports/secrets or arbitrary names from the optional service file.
            if filename == "memory-mock.env" and key not in MEMORY_ENV_KEYS:
                continue
            value = value.strip()
            if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
                value = value[1:-1]
            if value:
                if key in MEMORY_ENV_KEYS:
                    if key in memory_sources and env[key] != value:
                        raise ValueError(f"Conflicting {key} in {memory_sources[key]} and {filename}")
                    memory_sources[key] = filename
                env[key] = value
    environment_path = home / "config/environment.yaml"
    if not environment_path.is_file():
        raise ValueError(f"Required machine-local config is missing: {environment_path}")
    settings = yaml.safe_load(environment_path.read_text(encoding="utf-8")) or {}
    if not isinstance(settings, dict):
        raise ValueError(f"{environment_path}: expected a mapping")
    base_url = str(settings.get("base_url") or "").rstrip("/")
    if base_url:
        env["NEXENT_BASE_URL"] = base_url.removesuffix("/zh")
    services = settings.get("services") or {}
    for name, variable in {
        "config": "NEXENT_CONFIG_URL", "data_process": "NEXENT_DATA_PROCESS_URL",
        "northbound": "NEXENT_NORTHBOUND_URL", "runtime": "NEXENT_RUNTIME_URL",
    }.items():
        service = services.get(name, {}) if isinstance(services, dict) else {}
        if isinstance(service, dict) and service.get("url"):
            env[variable] = str(service["url"]).rstrip("/")
    # Preserve explicit operator overrides while bridging the maintained YAML
    # asset into the existing D4 variable. Never invent a container definition.
    mcp_path = home / "config/mcp.yaml"
    if not env.get("NEXENT_TEST_MCP_CONTAINER_CONFIG") and mcp_path.is_file():
        mcp_settings = yaml.safe_load(mcp_path.read_text(encoding="utf-8")) or {}
        configured = mcp_settings.get("container_config") if isinstance(mcp_settings, dict) else None
        if configured:
            try:
                definition = json.loads(configured) if isinstance(configured, str) else configured
            except ValueError:
                raise ValueError("config/mcp.yaml container_config must contain valid JSON") from None
            if not isinstance(definition, dict):
                raise ValueError("config/mcp.yaml container_config must contain an object")
            env["NEXENT_TEST_MCP_CONTAINER_CONFIG"] = json.dumps(definition, ensure_ascii=False)
    env.update(NEXENT_REPO=str(repo), NEXENT_TEST_HOME=str(home), TEST_ROOT=str(home))
    env.update(password_overrides)
    return env


def d4_plan(case_path: Path, result_dir: Path, phase: str | None = None) -> Path:
    source = yaml.safe_load(case_path.read_text(encoding="utf-8"))
    case = source["case"]
    def numbered(values: list[str]) -> str:
        return "\n".join(f"{number}. {value}" for number, value in enumerate(values, 1))
    steps = [entry["action"] for entry in case["steps"]]
    preconditions, assertions = case["preconditions"], case["expected_results"]
    phases = (case.get("test_data") or {}).get("deployment_phases")
    if phases:
        scheduled = [index for selected in phases.values() for index in selected["steps"]]
        if sorted(scheduled) != list(range(1, len(steps) + 1)):
            raise ValueError("Each D4 contract step must belong to exactly one deployment phase")
        if phase not in phases:
            raise ValueError("This D4 case requires a managed deployment phase")
        selected = phases[phase]
        steps = [steps[index - 1] for index in selected["steps"]]
        preconditions, assertions = selected["preconditions"], selected["assertions"]
    source_ref = case.get("source") or {}
    item = {
        "id": case["case_id"], "stage": "D4", "kind": "journey", "priority": case["priority"],
        "title": case["title"], "source_sheet": source_ref.get("legacy_sheet", "case.yaml"),
        "source_row": source_ref.get("legacy_row", 0),
        "preconditions": numbered(preconditions),
        "steps": numbered(steps), "assertions": numbered(assertions),
        "local_assets": str(case.get("test_data") or "case-local declared assets"),
        "blocking_rule": str(case.get("objective") or "All listed assertions must pass"),
    }
    plan = result_dir / "agent-input/execution-plan.json"
    plan.parent.mkdir(parents=True, exist_ok=True)
    plan.write_text(json.dumps({"schema_version": 1, "mode": "local-targeted", "items": [item]},
                               ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return plan


def command_for(record: dict, repo: Path, result_dir: Path, env: dict[str, str], *, coverage: bool = False) -> tuple[list[list[str]], Path]:
    entry = record["execution"]["implementations"][0]
    script = repo / entry["file"]
    framework = entry["framework"]
    if coverage and record["stage"] != "D1":
        raise ValueError("Code coverage collection is supported only for D1")
    if framework == "pytest":
        return [[sys.executable, "-m", "pytest", "-c", str(repo / "test-e2e/pytest.ini"),
                 str(script), f"--junitxml={result_dir / 'junit.xml'}",
                 *(python_arguments(repo, result_dir / "coverage/python", env) if coverage else [])]], repo
    if framework == "custom" and script.suffix in {".ts", ".js", ".mjs"}:
        node = shutil.which("node")
        if not node:
            raise ValueError("node is required for the case-local Node test")
        return [[node, "--test", "--test-reporter=tap", str(script)]], repo
    if framework == "vitest":
        package = repo / "test-e2e/infra/automation/d1/frontend"
        binary = package / "node_modules/vitest/vitest.mjs"
        if not binary.is_file():
            raise ValueError(f"Vitest dependencies are not installed in {package}")
        node = shutil.which("node")
        if not node:
            raise ValueError("node is required for D1 frontend cases")
        return [[node, str(binary), "run", "--config", str(package / "vitest.config.ts"),
                 str(script),
                 "--reporter=default", "--reporter=junit",
                 f"--outputFile.junit={result_dir / 'junit.xml'}",
                 *(frontend_arguments(result_dir / "coverage/frontend") if coverage else [])]], package
    if framework == "playwright":
        package = repo / "test-e2e/infra/automation/d4"
        binary = package / "node_modules/playwright/cli.js"
        if not binary.is_file():
            binary = repo / "frontend/node_modules/playwright/cli.js"
        if not binary.is_file():
            raise ValueError("Playwright dependencies are not installed in the D4 or frontend package")
        node = shutil.which("node")
        if not node:
            raise ValueError("node is required for D4 browser cases")
        env["NODE_PATH"] = str(binary.parent.parent) + os.pathsep + env.get("NODE_PATH", "")
        env["FIXED_TEST_PYTHON"] = sys.executable
        env["D4_PLAYWRIGHT_OUTPUT_DIR"] = str(result_dir / "d4/.playwright-internal")
        control = repo / "test-e2e/infra/automation/d4/control.py"
        plan = d4_plan(repo / "test-e2e/cases" / record["case_id"] / "case.yaml", result_dir,
                       phase=env.get("NEXENT_CORE_PHASE"))
        queue = result_dir / "agent-input/d4-queue.json"
        results = result_dir / "checkpoints/results.jsonl"
        results.parent.mkdir(parents=True, exist_ok=True)
        env["D4_QUEUE"] = str(queue)
        env["D4_RESULTS"] = str(results)
        import real_ui_campaign
        setup = real_ui_campaign.ui_commands(repo, env) if record["case_id"] == real_ui_campaign.CASE else []
        return [
            *setup,
            [sys.executable, str(control), "prepare", "--plan", str(plan), "--results", str(results),
             "--result-dir", str(result_dir), "--output", str(queue)],
            [node, str(binary), "test", "--config", str(package / "playwright.config.ts"),
             script.relative_to(repo / "test-e2e/cases").as_posix(), "--grep", entry["selector"]],
            [sys.executable, str(control), "audit", "--queue", str(queue), "--results", str(results),
             "--result-dir", str(result_dir)],
        ], repo
    raise ValueError(f"Unsupported execution framework for {record['case_id']}: {framework}")


def junit_outcome(path: Path) -> tuple[str, dict[str, int]]:
    if not path.is_file():
        return "AUTOMATION_ERROR", {"tests": 0, "failures": 0, "errors": 0, "skipped": 0}
    try:
        cases = list(ElementTree.parse(path).getroot().iter("testcase"))
    except ElementTree.ParseError:
        return "AUTOMATION_ERROR", {"tests": 0, "failures": 0, "errors": 0, "skipped": 0}
    counts = {
        "tests": len(cases),
        "failures": sum(case.find("failure") is not None for case in cases),
        "errors": sum(case.find("error") is not None for case in cases),
        "skipped": sum(case.find("skipped") is not None for case in cases),
    }
    if not counts["tests"]:
        return "AUTOMATION_ERROR", counts
    if counts["failures"] or counts["errors"]:
        return "FAIL", counts
    if counts["skipped"]:
        reasons = [str(node.get('message', '')) + ' ' + str(node.text or '')
                   for case in cases if (node := case.find('skipped')) is not None]
        # Preserve explicit policy/safety/dependency reasons; a mixed or
        # unexplained skip remains BLOCKED, never PASS.
        for status in ('SKIPPED_BY_SAFETY', 'SKIPPED_BY_POLICY', 'BLOCKED_BY_DEPENDENCY'):
            if status == 'SKIPPED_BY_POLICY' and counts['skipped'] != counts['tests']:
                continue
            if all(status + ':' in reason for reason in reasons):
                return status, counts
        return "BLOCKED", counts
    return "PASS", counts


def tap_outcome(path: Path) -> tuple[str, dict[str, int]]:
    summary = dict((key, int(value)) for key, value in re.findall(
        r"(?m)^(?:#|ℹ) (tests|pass|fail|skipped|todo|cancelled) (\d+)\s*$",
        path.read_text(encoding="utf-8", errors="replace")))
    if not summary.get("tests"):
        return "AUTOMATION_ERROR", summary
    if summary.get("fail"):
        return "FAIL", summary
    if summary.get("skipped") or summary.get("todo") or summary.get("cancelled"):
        return "BLOCKED", summary
    return ("PASS" if summary.get("pass") == summary["tests"] else "AUTOMATION_ERROR"), summary


def result_reason(value: object, env: dict[str, str]) -> str:
    """Keep actionable local diagnostics without copying configured credentials."""
    text = re.sub(r"\x1b\[[0-9;]*m", "", str(value or ""))
    for name, secret in sorted(env.items(), key=lambda item: len(item[1]), reverse=True):
        if len(secret) >= 4 and re.search(r"PASSWORD|SECRET|TOKEN|API_?KEY", name, re.I):
            text = text.replace(secret, "[REDACTED]")
    return text[:4000]


def pytest_failure_details(result_dir: Path, case_id: str, stage: str,
                           summary: dict[str, int], env: dict[str, str]) -> dict:
    """Refine a complete Case checkpoint, never turn failures/cleanup green."""
    if not summary.get('tests'):
        return {}
    try:
        rows = [json.loads(line) for line in
                (result_dir / 'checkpoints/results.jsonl').read_text(encoding='utf-8').splitlines()
                if line.strip()]
        if len(rows) != 1:
            return {}
        row = rows[0]
        members = row.get('member_results')
        if members is not None:
            if (row.get('expected_items') != summary['tests'] or
                    row.get('completed_items') != summary['tests'] or
                    len({item['nodeid'] for item in members}) != summary['tests']):
                return {}
            if any(item.get('result') == 'FAIL' for item in members):
                return {}
        elif summary.get('tests') != 1 or summary.get('failures', 0) + summary.get('errors', 0) != 1:
            return {}
        allowed = {'BLOCKED', 'BLOCKED_BY_DEPENDENCY', 'TIMEOUT', 'AUTOMATION_ERROR'}
        if row.get('case_id') != case_id or row.get('stage') != stage or row.get('result') not in allowed:
            return {}
        return {'status': row['result'], 'reason': result_reason(row.get('failure_reason'), env),
                'dependency_case_id': row.get('dependency_case_id'), 'asset_role': row.get('asset_role')}
    except (OSError, ValueError, TypeError, AttributeError):
        return {}


def playwright_outcome(result_dir: Path, case_id: str, env: dict[str, str]) -> dict:
    """Read the audited terminal record, not just Playwright's process exit."""
    try:
        rows = [json.loads(line) for line in
                (result_dir / "checkpoints/results.jsonl").read_text(encoding="utf-8").splitlines()
                if line.strip()]
        if len(rows) != 1 or rows[0].get("case_id") != case_id or rows[0].get("stage") != "D4":
            raise ValueError("missing, duplicate, or foreign D4 terminal record")
        row = rows[0]
        terminal = json.loads((result_dir / "d4" / case_id / "status.json").read_text(encoding="utf-8"))
        allowed = {"PASS", "FAIL", "TIMEOUT", "AUTOMATION_ERROR", "BLOCKED",
                   "BLOCKED_BY_DEPENDENCY", "SKIPPED", "SKIPPED_BY_SAFETY"}
        if (row.get("result") not in allowed or terminal.get("case_id") != case_id or
                terminal.get("status") != row["result"]):
            raise ValueError("D4 terminal status and checkpoint disagree")
        assertions = json.loads((result_dir / "d4" / case_id / "assertions.json").read_text(encoding="utf-8"))
        cleanup_failed = (assertions.get("cleanup") or {}).get("status") == "FAIL"
        return {"status": "BLOCKED" if row["result"].startswith("SKIPPED") else row["result"],
                "journey_result": row["result"],
                "reason": result_reason(row.get("failure_reason"), env) or None,
                "evidence": row.get("evidence", []), "cleanup_failed": cleanup_failed}
    except (OSError, ValueError, AttributeError, TypeError) as exc:
        return {"status": "AUTOMATION_ERROR", "reason": f"Invalid D4 terminal evidence: {type(exc).__name__}",
                "evidence": [], "cleanup_failed": False}


def _augment_pythonpath(env: dict[str, str], repo: Path) -> None:
    """Expose the shared automation package to case-local test subprocesses.

    The suite worker builds the same path explicitly; the targeted runner adds
    it here so case scripts importing ``shared.*`` resolve identically in both.
    """
    automation = str(repo / "test-e2e/infra/automation")
    if automation in env.get("PYTHONPATH", ""):
        return
    env["PYTHONPATH"] = os.pathsep.join(filter(None, [
        automation, str(repo), str(repo / "backend"), str(repo / "sdk"), env.get("PYTHONPATH", ""),
    ]))


def run_one(record: dict, repo: Path, home: Path, env: dict[str, str], *, result_dir: Path | None = None,
            coverage: bool = False, enforce_timeout: bool = True) -> tuple[str, str, Path]:
    case_id = record["case_id"]
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    if result_dir is None:
        result_dir = home / "runs" / "repository-local" / f"{stamp}-{case_id}"
        result_dir.mkdir(parents=True, exist_ok=False)
    else:
        result_dir = result_dir.resolve()
        if not result_dir.is_relative_to(home.resolve() / "runs"):
            raise ValueError("Case result directory must stay under test-home/runs")
        result_dir.mkdir(parents=True, exist_ok=True)
    if os.name != "nt":
        result_dir.chmod(0o700)
    run_env = dict(env, RESULT_DIR=str(result_dir))
    _augment_pythonpath(run_env, repo)
    commands, cwd = command_for(record, repo, result_dir, run_env, coverage=coverage)
    framework = record["execution"]["implementations"][0]["framework"]
    exit_code = 0
    timeout_seconds = record["execution"].get("timeout_seconds") if enforce_timeout else None
    deadline = time.monotonic() + timeout_seconds if timeout_seconds is not None else None
    timed_out = False
    cleanup_failed = False
    step_results = []
    last_log = result_dir / "step-1.log"
    for number, command in enumerate(commands, 1):
        log = result_dir / f"step-{number}.log"
        last_log = log
        try:
            if deadline is not None:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise subprocess.TimeoutExpired(command, timeout_seconds)
                code = logged(command, cwd, run_env, log, remaining, raise_on_timeout=True)
            else:
                with log.open("w", encoding="utf-8") as output:
                    result = subprocess.run(command, cwd=cwd, env=run_env, stdout=output, stderr=subprocess.STDOUT,
                                            check=False)
                    code = result.returncode
        except CommandTimeoutCleanupError:
            timed_out, cleanup_failed, code = True, True, 2
            with log.open("a", encoding="utf-8") as output:
                output.write("Case execution deadline exceeded; owned process cleanup failed.\n")
        except subprocess.TimeoutExpired:
            timed_out, code = True, 124
            with log.open("a", encoding="utf-8") as output:
                output.write("Case execution deadline exceeded; owned process cleanup completed.\n")
        except OSError as exc:
            with log.open("a", encoding="utf-8") as output:
                output.write(f"Command could not start: {type(exc).__name__}\n")
            code = 2
        step_results.append({"step": number, "exit_code": code, "log": log.name})
        if code:
            exit_code = exit_code or code
            # Failed journeys intentionally return nonzero. Audit their evidence
            # as well; only a failed prepare prevents the browser/audit commands.
            if not (framework == "playwright" and number == len(commands) - 1):
                break
    status = "PASS" if exit_code == 0 else "EXECUTION_FAILED"
    summary = None
    details = {"reason": None, "evidence": [item["log"] for item in step_results]}
    if framework in {"pytest", "vitest"}:
        observed, summary = junit_outcome(result_dir / "junit.xml")
        if observed != "PASS" or exit_code == 0:
            status = observed
        if framework == 'pytest' and observed == 'FAIL':
            refined = pytest_failure_details(result_dir, case_id, record['stage'], summary, run_env)
            if refined:
                status = refined.pop('status')
                details.update(refined)
    elif framework == "custom":
        observed, summary = tap_outcome(last_log)
        if observed != "PASS" or exit_code == 0:
            status = observed
    elif framework == "playwright":
        if len(step_results) == len(commands) and step_results[-1]["exit_code"] == 0:
            details.update(playwright_outcome(result_dir, case_id, run_env))
            status = details.pop("status")
        else:
            status = "AUTOMATION_ERROR"
            details["reason"] = "D4 preparation or terminal evidence audit failed; inspect step logs"
    if timed_out:
        status = "AUTOMATION_ERROR"
        details["reason"] = (
            "Case deadline exceeded and process cleanup failed; inspect step logs" if cleanup_failed else
            f"Case execution deadline exceeded ({timeout_seconds} seconds); inspect step logs"
        )
        details["cleanup_failed"] = cleanup_failed
    elif status == "PASS" and exit_code:
        status = "AUTOMATION_ERROR"
        details["reason"] = "Process exited nonzero despite a PASS result; inspect step logs"
    if status != "PASS" and not details["reason"]:
        details["reason"] = f"{framework} reported {status}; inspect local evidence"
    execution_status = status
    acceptance = execution_report(record, result_dir, execution_status)
    if status == "PASS" and acceptance["status"] in {"INCOMPLETE", "FAIL", "BLOCKED"}:
        status = acceptance["status"]
        details["reason"] = "Mapped acceptance tests were missing, blocked or failed; inspect acceptance-execution.json"
    (result_dir / "acceptance-execution.json").write_text(
        json.dumps(acceptance, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (result_dir / "status.json").write_text(json.dumps({
        "schema_version": 1, "case_id": case_id,
        "stage": record["stage"], "status": status,
        "execution_status": execution_status, "acceptance_status": acceptance["status"],
        "acceptance_semantic_review": acceptance["semantic_review"],
        "exit_code": exit_code, "timed_out": timed_out, "steps_completed": number,
        "command_results": step_results, **details,
        **({"test_summary": summary} if summary is not None else {}),
    }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return case_id, status, result_dir


def run_prepared_d4_case(case_id: str, repo: Path, home: Path, env: dict[str, str]) -> int:
    """Use the same owned preparation and cleanup as the repository suite.

    The suite worker calls run_one directly after preparing declared assets,
    so routing the CLI here does not recurse back into this entry point.
    """
    launcher = repo / "test-e2e/infra/scripts/run-suite.py"
    return subprocess.run(
        [sys.executable, str(launcher), "run", "--test-home", str(home),
         "--case", case_id, "--execute"],
        cwd=repo, env=env, check=False,
    ).returncode


def _load_ops_monitoring_runtime():
    automation = str(Path(__file__).resolve().parents[1] / "automation")
    if automation not in sys.path:
        sys.path.insert(0, automation)
    from shared import ops_monitoring_runtime

    return ops_monitoring_runtime


def _ensure_ops_monitoring_runtime(module, repo: Path, home: Path, case_ids: list[str]):
    """Start the shared isolated Ops monitoring environment for the direct runner.

    Returns ``(runtime, error)``.  When startup fails the runtime object is
    still returned so ``cleanup()`` can reclaim partially-created resources.
    """
    if not module.requires_ops_monitoring_runtime([{"case_id": case_id} for case_id in case_ids]):
        return None, None
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    record_dir = home / "runs/repository-local" / f"{stamp}-ops-monitoring"
    runtime = module.OpsMonitoringRuntime(repo, record_dir=record_dir)
    try:
        runtime.start()
        return runtime, None
    except Exception as exc:
        return runtime, f"{type(exc).__name__}: {str(exc)[:500]}"
    except BaseException:
        # KeyboardInterrupt / SystemExit must propagate, not become a dependency
        # block.  Reclaim this batch's resources first and re-raise.
        try:
            runtime.cleanup()
        except Exception:
            pass
        raise


def _interrupt_on_term(signum, frame):
    raise KeyboardInterrupt


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("case_ids", nargs="*")
    parser.add_argument("--test-home", type=Path)
    parser.add_argument("--list", action="store_true", help="List case IDs and stages without running")
    parser.add_argument("--coverage", action="store_true", help="Collect D1 Python and frontend coverage separately")
    args = parser.parse_args()
    repo = repository_root()
    issues, registry = inspect(repo)
    if issues:
        raise ValueError(f"Formal execution bindings contain {len(issues)} validation issue(s)")
    cases = {record["case_id"]: record for record in registry["cases"]}
    if args.list:
        for record in registry["cases"]:
            print(f"{record['case_id']}\t{record['stage']}\t{record['status']}\t"
                  f"{record['execution']['implementations'][0]['framework'] if record['execution'] else '-'}")
        return 0
    if not args.case_ids:
        parser.error("Pass one or more Case IDs, or --list")
    unknown = sorted(set(args.case_ids) - cases.keys())
    if unknown:
        parser.error("Unknown Case IDs: " + ", ".join(unknown))
    unavailable = [case_id for case_id in args.case_ids
                   if cases[case_id]["status"] != "active" or not cases[case_id]["execution"]]
    if unavailable:
        parser.error("Not executable: " + ", ".join(unavailable))
    if args.coverage and any(cases[case_id]["stage"] != "D1" for case_id in args.case_ids):
        parser.error("--coverage requires exclusively D1 Case IDs")
    home = args.test_home or Path(os.environ.get("NEXENT_TEST_HOME", ""))
    if not str(home) or str(home) == ".":
        parser.error("Set --test-home or NEXENT_TEST_HOME to a machine-local directory")
    home = home.resolve()
    if home.is_relative_to(repo):
        parser.error("Test home must be outside the Git checkout")
    from deployment_exceptions import ISOLATED_CORE_REASON, assert_recovered, catalog
    assert_recovered(home)
    env = machine_environment(home, repo)
    rules = catalog(repo)
    requested = set(args.case_ids)
    if len(requested) > 1 and requested.intersection(rules.get("isolated_core_cases", ())):
        parser.error(ISOLATED_CORE_REASON)
    exceptions = rules["cases"]
    if requested.intersection(exceptions.keys() | rules.get("dual_core_cases", {}).keys()):
        command = [sys.executable, str(repo / "test-e2e/infra/scripts/run-suite.py"),
                   "run", "--test-home", str(home), "--execute"]
        for case_id in dict.fromkeys(args.case_ids):
            command.extend(["--case", case_id])
        return subprocess.run(command, cwd=repo, env=env, check=False).returncode
    ops_monitoring = _load_ops_monitoring_runtime()
    monitoring_ids = set(ops_monitoring.OPS_MONITORING_CASE_IDS)
    runtime = None
    failed = 0
    data_files = []
    previous_handler = signal.signal(signal.SIGTERM, _interrupt_on_term)
    try:
        runtime, runtime_error = _ensure_ops_monitoring_runtime(ops_monitoring, repo, home, args.case_ids)
        for case_id in dict.fromkeys(args.case_ids):
            if runtime_error and case_id in monitoring_ids:
                print(f"{case_id}: BLOCKED_BY_DEPENDENCY: {runtime_error}")
                failed += 1
                continue
            if cases[case_id]["stage"] == "D4":
                failed += run_prepared_d4_case(case_id, repo, home, env) != 0
                continue
            case_env = runtime.case_environment(case_id, env) if runtime is not None else env
            actual_id, status, result_dir = run_one(cases[case_id], repo, home, case_env, coverage=args.coverage)
            print(f"{actual_id}: {status}; local evidence: {result_dir}")
            failed += status != "PASS"
            if args.coverage and cases[case_id]["execution"]["implementations"][0]["framework"] == "pytest":
                data_files.append(result_dir / "coverage/python/.coverage")
    finally:
        try:
            if runtime is not None and not runtime.cleanup():
                print("Ops monitoring runtime cleanup failed; inspect machine-local cleanup-record.json", file=sys.stderr)
                failed += 1
        finally:
            signal.signal(signal.SIGTERM, previous_handler)
    if data_files:
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        directory = home / "runs/repository-local" / f"{stamp}-d1-coverage"
        python_report(repo, directory / "python", data_files)
        print(f"Python coverage: {directory / 'python'}")
    return 1 if failed else 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        raise SystemExit(130) from None
    except ValueError as exc:
        print(f"Runner configuration error: {exc}", file=sys.stderr)
        raise SystemExit(2) from exc
