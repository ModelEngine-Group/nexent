# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Case-local plan, preflight and batch runner, independent of the old V5 controller."""
from __future__ import annotations

import argparse
from collections import Counter
from contextlib import ExitStack, contextmanager, nullcontext
from functools import partial
import importlib.metadata
from itertools import groupby, islice
import json
import os
import shlex
from pathlib import Path
import select
import shutil
import signal
import subprocess
import sys
from tempfile import TemporaryDirectory
import tomllib
import time
import uuid

import yaml
from jsonschema import Draft202012Validator
from packaging.requirements import Requirement

from daily_docker import docker_plan, refresh_web
from run_cases import machine_environment, run_one, result_reason
from report_ownership import enrich as enrich_ownership
from ext_attach import ExtKnowledgeAttach
from launch_runtime import test_python
from local_preflight import live_service_problems, static_config_problems
from node_preflight import node_toolchain_problems
from static_assets import entries as static_entries, inventory as static_inventory
from suite_runtime import (
    BatchLock, config_fingerprint, finalize, fingerprint, logged, logged_parallel, now, render_report, save,
)
from suite_resume import prepare_resume
from suite_services import controlled_services
from suite_terminal import notification_text
from test_asset_lib import repository_root
from validate_execution import inspect

STAGES = [f"D{i}" for i in range(1, 6)]
BLOCKED_RESULTS = {"BLOCKED", "BLOCKED_BY_DEPENDENCY"}
D4_DEFAULT_CASE_TIMEOUT_SECONDS = 600
D4_WORKER_GRACE_SECONDS = 240  # Includes up to 180s for asynchronous KB deletion.
D4_WORKER_TEMP_ENV = "NEXENT_D4_WORKER_TEMP_DIR"


def case_timeout_seconds(record, settings):
    default = settings["case_timeout_seconds"]
    if record["stage"] == "D4":
        default = min(default, D4_DEFAULT_CASE_TIMEOUT_SECONDS)
    return record["execution"].get("timeout_seconds", default)


def static_requirements(repo, records, *, daily, catalog=None):
    """Daily checks the full catalog; targeted runs check declared/direct references."""
    if daily:
        return None
    catalog = static_entries() if catalog is None else catalog
    selected = set()
    for record in records:
        if not record.get("execution") or record.get("status") != "active":
            continue
        selected.update(record["execution"].get("required_assets") or [])
        case_path = repo / "test-e2e/cases" / record["case_id"] / "case.yaml"
        text = case_path.read_text(encoding="utf-8") if case_path.is_file() else ""
        implementations = record["execution"].get("implementations", [])
        if implementations:
            text += (repo / implementations[0]["file"]).read_text(encoding="utf-8")
        for item in catalog:
            category = item["path"].split("/", 1)[0]
            if (item["asset_id"] in text or f"assets/{item['path']}" in text or
                    f"assets/{category}/" in text):
                selected.add(item["asset_id"])
    catalog_ids = {item["asset_id"] for item in catalog}
    catalog_paths = {item["path"] for item in catalog}
    return {value for value in selected if value in catalog_ids or value in catalog_paths}


def static_blocks(repo, records, rows):
    """Retain unavailable fixtures as per-Case prerequisites, never as PASS."""
    unavailable = [row for row in rows if row["destination"] != "READY"]
    if not unavailable:
        return {}
    catalog = static_entries()
    blocked = {}
    for record in records:
        required = static_requirements(repo, [record], daily=False, catalog=catalog)
        problems = [f"Static asset {row['asset_id']} ({row['path']}): {row['destination']}"
                    for row in unavailable if required & {row["asset_id"], row["path"]}]
        if problems:
            blocked[record["case_id"]] = problems
    return blocked


def config(repo, home):
    path = home / "config/pipeline.yaml"
    payload = yaml.safe_load(path.read_text(encoding="utf-8")) if path.is_file() else {
        "schema_version": 1, "case_timeout_seconds": 1800, "command_timeout_seconds": 3600, "hooks": {}}
    schema = json.loads((repo / "test-e2e/infra/config/pipeline.schema.json").read_text(encoding="utf-8"))
    errors = sorted(Draft202012Validator(schema).iter_errors(payload), key=lambda error: str(error.path))
    if errors:
        # Never echo arbitrary config values, which may contain credentials.
        raise ValueError("Invalid pipeline configuration at " + ", ".join(str(list(error.path)) for error in errors))
    return payload


def selection(repo, args, *, daily=False, worker=False):
    issues, registry = inspect(repo, case_ids=set(args.case or []) if worker else None)
    if issues and not (daily or worker):
        raise ValueError(f"Invalid test assets: {len(issues)} binding issues")
    records = registry["cases"]
    if issues:
        from validation_policy import apply_blocks, report
        records = apply_blocks(records, report(repo, issues, records))
    selected_ids = set(args.case or [])
    if args.change:
        found = []
        for path in (repo / "test-e2e/changes").rglob("*.yaml"):
            change = yaml.safe_load(path.read_text(encoding="utf-8")).get("change", {})
            if change.get("change_id") == args.change:
                found.append(change)
        if len(found) != 1:
            raise ValueError("Change ID must match exactly one repository record")
        for values in found[0].get("affected_cases", {}).values():
            selected_ids.update(values)
        if not selected_ids:
            raise ValueError("Change has no affected Cases")
    unknown = selected_ids - {record["case_id"] for record in records}
    if unknown:
        raise ValueError("Unknown Case IDs: " + ", ".join(sorted(unknown)))
    result = [record for record in records
              if (not selected_ids or record["case_id"] in selected_ids)
              and (not args.stage or record["stage"] in args.stage)
              and (not args.feature or record["feature_id"] in args.feature)]
    if not result:
        raise ValueError("Selection contains no cases")
    return sorted(result, key=lambda record: (record["stage"], record["case_id"]))


def doctor(repo, home, records, *, live=False, common_only=False):
    problems = static_config_problems(home, records, repo=repo, common_only=common_only)
    expected_runtime = (home / "runtime/test-venv").resolve()
    if Path(sys.prefix).resolve() != expected_runtime or not test_python(home).is_file():
        problems.append("Run this suite with the dedicated <test-home>/runtime/test-venv Python")
    if sys.version_info[:2] != (3, 11):
        problems.append("Product runtime requires Python 3.11")
    if common_only:
        if live and not problems:
            problems.extend(live_service_problems(home))
        return sorted(set(problems))
    for project in ("backend", "sdk"):
        data = tomllib.loads((repo / project / "pyproject.toml").read_text(encoding="utf-8"))
        for declaration in data["project"]["dependencies"]:
            req = Requirement(declaration)
            if req.marker and not req.marker.evaluate():
                continue
            try:
                version = importlib.metadata.version(req.name)
                # Backend owns the shared graph; SDK conflicting pins need separate review.
                if project == "backend" and req.specifier and version not in req.specifier:
                    problems.append(f"backend dependency mismatch: {req.name} {version} needs {req.specifier}")
            except importlib.metadata.PackageNotFoundError:
                problems.append(f"missing {project} dependency: {req.name}")
    frameworks = {record["execution"]["implementations"][0]["framework"] for record in records if record["execution"]}
    problems.extend(node_runtime_problems(repo, home, frameworks))
    if live and not problems:
        problems.extend(live_service_problems(home))
    return sorted(set(problems))


def node_runtime_problems(repo, home, frameworks, *, environment=None):
    """Check one selected Node toolchain once, without installing dependencies."""
    problems = []
    if frameworks & {"vitest", "playwright", "custom"}:
        node = shutil.which("node")
        if not node:
            problems.append("Node.js >=22 is required")
        else:
            try:
                version = subprocess.check_output([node, "--version"], text=True, timeout=10).strip()
                if int(version.lstrip("v").split(".")[0]) < 22:
                    problems.append("Node.js >=22 is required")
            except (OSError, ValueError, subprocess.SubprocessError):
                problems.append("Cannot verify Node.js >=22")
        if problems:
            return problems
    for framework, relative in (
        ("vitest", "d1/frontend/node_modules/vitest/vitest.mjs"),
        ("playwright", "d4/node_modules/playwright/cli.js"),
    ):
        if framework in frameworks and not (repo / "test-e2e/infra/automation" / relative).is_file():
            problems.append(f"missing locked {framework} toolchain")
    problems.extend(node_toolchain_problems(repo, home, frameworks, environment=environment))
    return sorted(set(problems))


def runtime_blocks(repo, home, records, *, environment=None):
    """Isolate known toolchain failures; opaque custom scripts check their own dependencies."""
    blocked = {}
    for framework in ("vitest", "playwright"):
        selected = [record for record in records if record.get("status") == "active"
                    and any(item.get("framework") == framework
                            for item in (record.get("execution") or {}).get("implementations", []))]
        if selected:
            problems = node_runtime_problems(repo, home, {framework}, environment=environment)
            for record in selected if problems else []:
                blocked.setdefault(record["case_id"], []).extend(problems)
    return blocked


def _ensure_ops_monitoring_runtime(repo, records, blocked_runtime, directory):
    """Start the shared isolated Ops monitoring environment once per batch.

    Returns the running runtime on success (the caller cleans it up in the
    batch ``finally``).  On failure the three monitoring cases are marked
    blocked and any partially-created resources are reclaimed immediately;
    every other case keeps executing.
    """
    automation = str(repo / "test-e2e/infra/automation")
    if automation not in sys.path:
        sys.path.insert(0, automation)
    from shared.ops_monitoring_runtime import (
        OpsMonitoringRuntime, eligible_monitoring_cases, monitoring_block_rows,
    )
    monitoring = eligible_monitoring_cases(records, blocked=set(blocked_runtime))
    if not monitoring:
        return None
    runtime = OpsMonitoringRuntime(repo, record_dir=directory / "ops-monitoring")
    try:
        runtime.start()
        return runtime
    except Exception as exc:
        reason = f"Isolated Ops monitoring environment unavailable: {type(exc).__name__}: {str(exc)[:500]}"
        rows = monitoring_block_rows(records, reason)
        for case_id, problems in rows.items():
            blocked_runtime.setdefault(case_id, []).extend(problems)
        save(directory / "d0/ops-monitoring-runtime.json", {
            "schema_version": 1, "ready": False, "reason": reason, "blocked_cases": sorted(rows),
        })
        try:
            runtime.cleanup()
        except Exception:
            pass
        return None
    except BaseException:
        # KeyboardInterrupt / SystemExit must terminate the batch, never become a
        # dependency block.  Reclaim this batch's resources first and re-raise.
        try:
            runtime.cleanup()
        except Exception:
            pass
        raise



def execute_hooks(name, settings, repo, home, directory, env):
    commands = settings["hooks"].get(name, [])
    if name == "build" and commands:
        from local_preflight import check_default_docker_bridge

        try:
            bridge = check_default_docker_bridge(env)
        except RuntimeError as exc:
            save(directory / "d0/docker-bridge.json", {"status": "FAIL", "reason": str(exc)})
            raise
        if bridge is not None:
            save(directory / "d0/docker-bridge.json", bridge)
    substitutions = {"{python}": sys.executable, "{repo}": str(repo), "{home}": str(home), "{run}": str(directory)}
    for index, command in enumerate(commands, 1):
        expanded = []
        for value in command:
            for key, replacement in substitutions.items():
                value = value.replace(key, replacement)
            expanded.append(value)
        code = logged(expanded, repo, env, directory / "logs" / f"{name}-{index}.log", settings["command_timeout_seconds"])
        if code:
            raise RuntimeError(f"{name} command {index} failed with exit {code}; inspect local log")

    if name == "preflight" and any("{repo}/deploy/docker/deploy.sh" in cmd
                                   for cmd in settings["hooks"].get("deploy", [])):
        receipt = refresh_web(env)
        save(directory / "d0/web-gateway.json", receipt)
        if receipt["status"] != "PASS":
            print("Web upstream check failed; see d0/web-gateway.json", flush=True)


def bind_result_directory(env: dict, directory) -> None:
    """Bind the Case result directory for the worker process and its children.

    Workers are one-Case processes, so setting the variable in this process
    too is race-free. Prerequisite failures raised before any preparation
    subprocess starts (e.g. the ext-knowledge attach gate) must still write
    their receipt through the same RESULT_DIR-scoped runtime directory
    instead of being dropped.
    """
    env["RESULT_DIR"] = str(directory)
    os.environ["RESULT_DIR"] = str(directory)


def dependency_failure_outcome(directory, env, *, outcome, exc, preparation_log=None):
    """Adopt a prerequisite-failure receipt into the worker outcome.

    Preparation steps and the ext-knowledge attach gate both write a typed
    receipt into the Case runtime directory. Attach failures raise before any
    preparation subprocess runs, so the receipt — not only the exception
    type — must map the outcome to BLOCKED / BLOCKED_BY_DEPENDENCY and keep
    the concrete reason in the batch report.
    """
    reason = type(exc).__name__
    evidence: list[str] = []
    if preparation_log:
        evidence.append(preparation_log.relative_to(directory).as_posix())
        reason = str(exc)
    try:
        receipt = json.loads((directory / 'runtime/preparation-failure.json').read_text(encoding='utf-8'))
        if outcome != 'TIMEOUT' and receipt.get('result') in {'BLOCKED', 'BLOCKED_BY_DEPENDENCY', 'TIMEOUT'}:
            outcome = receipt['result']
            reason = result_reason(receipt.get('reason') or receipt.get('error_type'), env)
            evidence.append('runtime/preparation-failure.json')
    except (OSError, ValueError, AttributeError):
        pass
    return outcome, reason, ({'evidence': evidence} if evidence else None)


def registered_cleanup(repo, directory, env, timeout, run_logged, *, force=False):
    output = directory / "runtime/cleanup-results.jsonl"
    command = [sys.executable, "-m", "shared.asset_cleanup", "--output", str(output)]
    if force:
        command.append("--force")
    return run_logged(command, repo, env, directory / "logs/cleanup.log", timeout)


def record_block_diagnostic(directory, row, record, definition, phase, sources, env):
    """Save a case-local decision receipt before publishing the result row."""
    reason = row.get("reason")
    if phase == "CASE_PLAN":
        status = record.get("status")
        explanations = []
        if status == "blocked":
            explanations.append("Case definition is marked blocked")
        if status == "manual" or record.get("automation") == "manual":
            explanations.append("Manual case is not run by this batch")
        if not record.get("execution"):
            explanations.append("Batch plan has no execution binding")
        source = definition.get("source")
        if status == "blocked" and isinstance(source, dict) and isinstance(source.get("blocked_reason"), str):
            explanations.append(source["blocked_reason"])
        reason = "; ".join(explanations) or "Case is not eligible for automatic execution"

    path = Path("cases") / record["case_id"] / "block-diagnostic.json"
    diagnostic = {
        "schema_version": 1, "case_id": record["case_id"], "stage": record["stage"], "result": row["result"],
        "recorded_at": now(), "phase": phase,
        "worker_started": phase in {"CASE_PREPARATION", "TEST_EXECUTION", "CASE_WORKER"},
        "case_status": record.get("status"), "automation": record.get("automation"),
        "has_execution_binding": bool(record.get("execution")),
        "reason": notification_text(result_reason(reason or "No more specific reason was recorded", env), env),
        "related_records": [name for name in sources if (directory / name).is_file()],
    }
    try:
        save(directory / path, diagnostic)
    except OSError as exc:
        print(f"{record['case_id']}: could not save block diagnostic ({type(exc).__name__})", flush=True)
    else:
        row["evidence"].append(path.as_posix())


def worker(repo, home, record, directory, settings):
    """Run one Case with its own asset registry; never clean another run's assets."""
    if record["stage"] == "D4" and sys.platform == "linux":
        inherited = os.environ.get(D4_WORKER_TEMP_ENV)
        with (nullcontext(inherited) if inherited else d4_worker_temp_directory()) as temporary:
            return _run_worker(repo, home, record, directory, settings, browser_temp=temporary)
    return _run_worker(repo, home, record, directory, settings)


def _run_worker(repo, home, record, directory, settings, *, browser_temp=None):
    case_started = time.monotonic()
    env = machine_environment(home, repo)
    env.pop(D4_WORKER_TEMP_ENV, None)
    if browser_temp:
        env.update(TMPDIR=browser_temp, TEMP=browser_temp, TMP=browser_temp)
    managed_profile = os.environ.get("NEXENT_CASE_DEPLOYMENT_PROFILE")
    env.pop("NEXENT_CASE_DEPLOYMENT_PROFILE", None)
    if managed_profile in {"tfp", "jiuwen"}:
        env["NEXENT_CASE_DEPLOYMENT_PROFILE"] = managed_profile
    env.pop("NEXENT_CORE_CAMPAIGN", None)
    env.pop("NEXENT_CORE_PHASE", None)
    if os.environ.get("NEXENT_CORE_CAMPAIGN"):
        from deployment_exceptions import CORE_PHASES, catalog

        policy = catalog(repo)["dual_core_cases"].get(record["case_id"])
        phase = os.environ.get("NEXENT_CORE_PHASE")
        if policy and phase in CORE_PHASES[policy]:
            env["NEXENT_CORE_CAMPAIGN"] = os.environ["NEXENT_CORE_CAMPAIGN"]
            env["NEXENT_CORE_PHASE"] = phase
            if record["case_id"] == "JIUWEN-DELEGATION-D4-001":
                env["NEXENT_DELEGATION_CORE"] = "jiuwen" if phase == "jiuwen" else "smolagents"
    # Keep all descendants in the worker group so the controller can terminate it.
    run_logged = partial(logged, new_session=False)
    automation = repo / "test-e2e/infra/automation"
    env["PYTHONPATH"] = os.pathsep.join([str(automation), str(repo), str(repo / "backend"), str(repo / "sdk"), env.get("PYTHONPATH", "")])
    bind_result_directory(env, directory)
    if record["stage"] == "D1" and os.environ.get("NEXENT_D1_PARALLEL_WORKER") == "1":
        # Keep framework caches and temporary files private to this Case.
        temporary = directory / "runtime" / "tmp"
        temporary.mkdir(parents=True, exist_ok=True)
        env.update(TMPDIR=str(temporary), TEMP=str(temporary), TMP=str(temporary))
        framework = record["execution"]["implementations"][0]["framework"]
        if framework == "pytest":
            base_temp = shlex.quote(f"--basetemp={temporary / 'pytest'}")
            env["PYTEST_ADDOPTS"] = f"{env.get('PYTEST_ADDOPTS', '')} -p no:cacheprovider {base_temp}"
        if framework == "vitest":
            env["NEXENT_D1_VITE_CACHE_DIR"] = str(temporary / "vite")
    if (home / "runtime/playwright-browsers").is_dir():
        env["PLAYWRIGHT_BROWSERS_PATH"] = str(home / "runtime/playwright-browsers")
    directory.mkdir(parents=True, exist_ok=True)
    review = record["execution"].get("preparation")
    # Online preparation must not be guessed from names or run every factory.
    if record["stage"] != "D1" and review is None:
        save(directory / "receipt.json", {"case_id": record["case_id"], "stage": record["stage"],
             "result": "BLOCKED", "reason": "Missing per-case preparation declaration",
             "blocked_phase": "CASE_PREPARATION", "evidence": []})
        return 1
    outcome = "AUTOMATION_ERROR"
    reason = None
    test_details = {}
    preparation_log = None
    test_started = False
    def preparation_failed(code, log):
        nonlocal outcome, preparation_log
        preparation_log = log
        outcome = "TIMEOUT" if code == 124 else "BLOCKED"
        raise RuntimeError("Preparation failed; inspect " + str(log.relative_to(directory)))
    required_mock_services = record["execution"].get("required_mock_services") or []
    services = controlled_services(
        repo, directory, env, bool((review or {}).get("anchors")),
        required_mock_services,
    )
    services_started = False
    # The ext-knowledge mock is a suite-owned controlled service. Starting it
    # here (and stopping it in the finally block) means cases no longer need a
    # machine-local attach YAML, identity or cross-batch lock. ExtKnowledgeAttach
    # still performs the per-case health check and reset over HTTP.
    ext = ExtKnowledgeAttach(
        repo, home, directory, env,
        required_mock_services,
        record["case_id"], record,
    )
    ext_attached = False
    try:
        services.__enter__()
        services_started = True
        ext.attach()
        ext_attached = True
        if (review or {}).get("anchors"):
            code = run_logged([sys.executable, str(automation / "prepare_anchor_assets.py")], repo, env,
                          directory / "logs/prepare-anchors.log", settings["command_timeout_seconds"])
            if code:
                preparation_failed(code, directory / "logs/prepare-anchors.log")
        for family in (review or {}).get("families", []):
            code = run_logged([sys.executable, "-m", "shared.prepare_local_assets", "--family", family],
                          repo, env, directory / "logs" / f"prepare-{family}.log", settings["command_timeout_seconds"])
            if code:
                preparation_failed(code, directory / "logs" / f"prepare-{family}.log")
        if (review or {}).get("special_assets"):
            code = run_logged([sys.executable, str(automation / "prepare_special_assets.py"), "--case", record["case_id"]],
                          repo, env, directory / "logs/prepare-special.log", settings["command_timeout_seconds"])
            if code:
                preparation_failed(code, directory / "logs/prepare-special.log")
        if (review or {}).get("d4_groups"):
            output = directory / "runtime/d4-shared-assets.env"
            command = [sys.executable, str(automation / "prepare_d4_shared_assets.py"), "--output", str(output)]
            for group in review["d4_groups"]:
                command += ["--group", group]
            code = run_logged(command, repo, env, directory / "logs/prepare-d4.log", settings["command_timeout_seconds"])
            if code:
                preparation_failed(code, directory / "logs/prepare-d4.log")
            for line in output.read_text(encoding="utf-8").splitlines():
                parts = shlex.split(line.removeprefix("export "))
                if len(parts) != 1 or "=" not in parts[0]:
                    raise ValueError("Invalid prepared D4 environment")
                key, value = parts[0].split("=", 1)
                env[key] = value
        # The controller owns this worker's whole process group and Case deadline.
        # Keep its commands in that group so outer cancellation also reclaims children.
        if record["stage"] == "D4":
            remaining_ms = int((case_timeout_seconds(record, settings) - (time.monotonic() - case_started)) * 1000)
            if remaining_ms <= 0:
                outcome, reason = "TIMEOUT", "D4 case budget exhausted during preparation"
            else:
                env["D4_CASE_TIMEOUT_MS"] = str(remaining_ms)
        if outcome != "TIMEOUT":
            test_started = True
            _, outcome, _ = run_one(record, repo, home, env, result_dir=directory, enforce_timeout=False)
            status_path = directory / "status.json"
            if status_path.is_file():
                test_details = json.loads(status_path.read_text(encoding="utf-8"))
                reason = test_details.get("reason")
    except Exception as exc:
        outcome, reason, failure_details = dependency_failure_outcome(
            directory, env, outcome=outcome, exc=exc, preparation_log=preparation_log)
        if failure_details:
            test_details = failure_details
    finally:
        # ext evidence first, then product-resource cleanup, then mock state
        # restoration and lock release; the pre-deployed Compose stack itself
        # is never stopped here.
        if ext_attached:
            ext.collect_evidence()
        cleanup_code = 1 if test_details.get("cleanup_failed") else 0
        registry = directory / "runtime/resolved-assets.yaml"
        if registry.exists():
            # Preserve failure evidence for the existing cleanup retention policy.
            checkpoint = directory / "checkpoints/results.jsonl"
            if not checkpoint.exists():
                checkpoint.parent.mkdir(parents=True, exist_ok=True)
                checkpoint.write_text(json.dumps({"case_id": record["case_id"], "result": outcome}) + "\n", encoding="utf-8")
            try:
                registered_cleanup_code = registered_cleanup(repo, directory, env, settings["command_timeout_seconds"],
                                                             run_logged, force=managed_profile == "tfp")
                cleanup_code = cleanup_code or registered_cleanup_code
            except Exception:
                cleanup_code = 2
        if ext_attached:
            cleanup_code = ext.release() or cleanup_code
        if services_started:
            try:
                services.__exit__(None, None, None)
            except Exception:
                cleanup_code = 2
        receipt = {"case_id": record["case_id"], "stage": record["stage"],
             "result": "CLEANUP_FAILED" if cleanup_code else outcome, "test_result": outcome,
             "cleanup_exit_code": cleanup_code, "reason": reason,
             "cleanup_reason": "Case cleanup failed; inspect runtime/cleanup-results.jsonl and logs/cleanup.log"
                if cleanup_code else None,
             "test_evidence": test_details.get("evidence", []), "evidence": [directory.name],
             "execution_status": test_details.get("execution_status", outcome),
             "acceptance_status": test_details.get("acceptance_status", "UNREVIEWED"),
             "acceptance_semantic_review": test_details.get("acceptance_semantic_review", "UNREVIEWED")}
        if receipt["result"] in BLOCKED_RESULTS:
            receipt["blocked_phase"] = "TEST_EXECUTION" if test_started else "CASE_PREPARATION"
        save(directory / "receipt.json", receipt)
    return 0 if outcome == "PASS" and not cleanup_code else 1


def execute(repo, home, records, settings, *, daily=False, resume=None, publish_latest=False, on_batch_created=None):
    from deployment_exceptions import assert_recovered, catalog, execute_campaign, groups
    assert_recovered(home, allow_retry=daily)
    if daily:
        from daily_recovery import current_retry
        retry = current_retry(home)
    else:
        retry = None
    validation = None
    if daily:
        from validation_policy import evaluate
        validation, all_records = evaluate(repo)
        by_id = {record["case_id"]: record for record in all_records}
        if len(records) != len(by_id) or {record["case_id"] for record in records} != set(by_id):
            raise ValueError("Daily must account for the full validated registry")
        records, scope = docker_plan(repo, [by_id[record["case_id"]] for record in records])
        validation["execution_scope"] = scope
    rules = catalog(repo)
    if any(profile != "local" for profile in groups(records, rules)):
        if resume:
            raise RuntimeError("Resume deployment campaigns only after recovery; select unresolved Cases for a new run")
        if not daily:
            issues, registry = inspect(repo)
            if issues:
                raise ValueError("Invalid execution assets")
            all_records = registry["cases"]
        return execute_campaign(repo, home, records, settings, daily=daily, publish_latest=publish_latest,
                                execute_one=partial(_execute, validation_report=validation) if daily else _execute,
                                all_records=all_records, hook=execute_hooks,
                                machine_env=machine_environment, validation_report=validation,
                                on_batch_created=on_batch_created)
    if retry is not None:
        raise RuntimeError("Pending Daily recovery requires an enabled deployment campaign")
    return _execute(repo, home, records, settings, daily=daily, resume=resume, publish_latest=publish_latest,
                    validation_report=validation, on_batch_created=on_batch_created)


def case_worker_command(record, home, directory, settings):
    case_id = record["case_id"]
    timeout = case_timeout_seconds(record, settings)
    if record["stage"] == "D4":
        timeout += D4_WORKER_GRACE_SECONDS
    return ([sys.executable, str(Path(__file__)), "worker", "--test-home", str(home),
             "--case", case_id, "--batch-dir", str(directory)],
            directory / "logs" / f"{case_id}.log", timeout)


def stop_d4_temp_processes(temporary):
    """Reclaim detached processes using this worker's private scratch path."""
    marker = os.fsencode(f"TMPDIR={temporary}")
    prefix = os.fsencode(temporary) + b"/"

    def owns(process):
        try:
            if process.stat().st_uid != os.geteuid():
                return False
            for argument in (process / "cmdline").read_bytes().split(b"\0"):
                if argument.partition(b"=")[2].startswith(prefix):
                    return True
            return marker in (process / "environ").read_bytes().split(b"\0")
        except (FileNotFoundError, ProcessLookupError, PermissionError):
            return False

    deadline = time.monotonic() + 5
    idle_since = None
    while True:
        found = False
        for process in Path("/proc").iterdir():
            if not process.name.isdecimal() or not owns(process):
                continue
            try:
                pidfd = os.pidfd_open(int(process.name))
                try:
                    # Recheck ownership in case the PID was reused before the handle was opened.
                    if not owns(process):
                        continue
                    found = True
                    signal.pidfd_send_signal(pidfd, signal.SIGKILL)
                    exited = select.poll()
                    exited.register(pidfd)
                    if not exited.poll(max(0, int((deadline - time.monotonic()) * 1000))):
                        raise RuntimeError("D4 process did not exit before temporary directory cleanup")
                finally:
                    os.close(pidfd)
            except (FileNotFoundError, ProcessLookupError):
                continue
        now = time.monotonic()
        if found:
            idle_since = None
        elif idle_since is None:
            idle_since = now
        elif now - idle_since >= 0.1:
            return
        if now >= deadline:
            raise RuntimeError("D4 processes remained active during temporary directory cleanup")
        # A detached Chromium child can still be starting while its parent exits.
        time.sleep(0.05)


@contextmanager
def d4_worker_temp_directory():
    # Chromium appends its own directory and a Unix socket name to TMPDIR.
    with TemporaryDirectory(prefix="nx-d4-", dir="/tmp") as temporary:
        try:
            yield temporary
        finally:
            # Playwright launches Chromium in a separate process group on Linux.
            stop_d4_temp_processes(temporary)


@contextmanager
def case_worker_environment(record, env):
    if record["stage"] == "D4" and sys.platform == "linux":
        # The controller can remove the directory even if it has to kill the worker.
        with d4_worker_temp_directory() as temporary:
            yield dict(env, **{D4_WORKER_TEMP_ENV: temporary})
    else:
        yield env


def run_case_wave(records, repo, home, directory, settings, env):
    commands = {record["case_id"]: case_worker_command(record, home, directory, settings) for record in records}
    with ExitStack() as scratch:
        environments = {record["case_id"]: scratch.enter_context(case_worker_environment(record, env))
                        for record in records}
        return logged_parallel(commands, repo, env, environments)


def can_parallelize_d1(record):
    """Admit active offline D1 Cases with an isolated test framework."""
    execution = record.get("execution") or {}
    implementations = execution.get("implementations") or []
    return (record["stage"] == "D1" and record["status"] == "active"
            and not record.get("asset_blocked") and not execution.get("run_serial")
            and len(implementations) == 1
            and implementations[0]["framework"] in {"pytest", "vitest", "custom"}
            and set(implementations[0].get("profiles", [])) <= {"mock"}
            and not execution.get("required_mock_services") and not execution.get("required_assets")
            and not any((execution.get("preparation") or {}).values()))


def dispatch_stage(records, *, workers, eligible, check_source, run_wave):
    """Preserve serial barriers and journal each wave in the original plan order."""
    for parallel, group in groupby(records, lambda record: workers > 1 and eligible(record)):
        if not parallel:
            for record in group:
                check_source()
                yield record, None
            continue
        while wave := list(islice(group, workers)):
            check_source()
            if len(wave) == 1:
                yield wave[0], None
                continue
            finished, interrupted = run_wave(wave)
            for record in wave:
                if record["case_id"] in finished:
                    yield record, finished[record["case_id"]]
            if interrupted:
                raise KeyboardInterrupt


def _execute(repo, home, records, settings, *, daily=False, resume=None, publish_latest=False, directory=None,
             on_result=None, validation_report=None, on_batch_created=None, deployment_profile=None, core_campaign=None):
    from deployment_exceptions import ISOLATED_CORE_REASON, catalog
    isolated_core_cases = set(catalog(repo)["isolated_core_cases"]) if daily or len(records) > 1 else set()
    directory = directory or home / "runs/repository-daily" / (now().replace(":", "").replace("+", "-") + "-" + uuid.uuid4().hex[:8])
    directory.mkdir(parents=True, exist_ok=False)
    if os.name != "nt":
        directory.chmod(0o700)
    if on_batch_created is not None:
        on_batch_created(directory)
    required_static = static_requirements(repo, records, daily=daily)
    provenance = {**fingerprint(repo), "config_sha256": config_fingerprint(home),
                  "batch_mode": "daily" if daily else "run", "full_static_assets": daily,
                  "required_static_assets": sorted(required_static or []),
                  "resumed_from": str(resume["source"]) if resume else None}
    report_records, ownership_warnings = enrich_ownership(repo, records, provenance["head"])
    ownership_by_case = {record["case_id"]: record for record in report_records}
    save(directory / "report-ownership.json", {
        "head": provenance["head"], "warnings": ownership_warnings,
        "cases": [{"case_id": record["case_id"], "git_last_modifier": record["git_last_modifier"],
                   "responsibility": record["responsibility"]} for record in report_records]})
    if resume:
        marker = resume["source"] / "resume-child.json"
        with os.fdopen(os.open(marker, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as output:
            json.dump({"child": str(directory), "at": now()}, output)
    save(directory / "provenance.json", provenance)
    save(directory / "plan.json", {"cases": records})
    save(directory / "pipeline.json", settings)
    if validation_report is not None:
        save(directory / "asset-validation.json", validation_report)
    reused_rows = {row["case_id"]: row for row in resume["rows"]} if resume else {}
    rows, error = [], None
    ops_runtime = None
    previous_handler = signal.signal(signal.SIGTERM, lambda *_: (_ for _ in ()).throw(KeyboardInterrupt()))
    state = {"status": "RUNNING", "started_at": now(), "stages": {f"D{i}": "PENDING" for i in range(7)}}
    save(directory / "status.json", state)
    print(f"Local batch: {directory}", flush=True)
    from suite_notify import notification_environment
    env = notification_environment(home)
    try:
        env = machine_environment(home, repo)
        env.pop("NEXENT_CASE_DEPLOYMENT_PROFILE", None)
        env.pop("NEXENT_CORE_CAMPAIGN", None)
        env.pop("NEXENT_CORE_PHASE", None)
        if deployment_profile in {"tfp", "jiuwen"}:
            env["NEXENT_CASE_DEPLOYMENT_PROFILE"] = deployment_profile
        if core_campaign is not None:
            env["NEXENT_CORE_CAMPAIGN"] = str(core_campaign)
            env["NEXENT_CORE_PHASE"] = deployment_profile
        if validation_report is not None and not validation_report.get("ready"):
            raise RuntimeError("Global or unclassified asset validation failure")
        state["stages"]["D0"] = "RUNNING"
        save(directory / "status.json", state)
        validation = 0 if validation_report is not None else logged(
            [sys.executable, str(repo / "test-e2e/infra/tools/validate_test_assets.py"),
             "--phase", "implementation"], repo, env, directory / "logs/validate.log", 180)
        if validation:
            raise RuntimeError("Formal asset validation failed")
        static_rows = static_inventory(home, selected=required_static)
        blocked_assets = static_blocks(repo, records, static_rows)
        save(directory / "d0/static-assets.json", {"scope": "full" if daily else "selected",
                                                   "assets": static_rows, "blocked_cases": blocked_assets})
        if daily:
            if any(not settings["hooks"].get(name) for name in ("build", "deploy", "preflight")):
                raise RuntimeError("Daily build/deploy/preflight hooks must be explicitly configured")
            dirty = subprocess.check_output(["git", "-C", str(repo), "status", "--porcelain", "--untracked-files=normal"], text=True)
            if dirty.strip():
                raise RuntimeError("Daily requires a clean committed checkout; local mode supports developer changes")
            for name in ("build", "deploy", "preflight"):
                execute_hooks(name, settings, repo, home, directory, env)
        state["stages"]["D0"] = "COMPLETE"
        blocked_runtime = runtime_blocks(repo, home, records, environment=env)
        for case_id, problems in blocked_assets.items():
            blocked_runtime.setdefault(case_id, []).extend(problems)
        ops_runtime = _ensure_ops_monitoring_runtime(repo, records, blocked_runtime, directory)
        save(directory / "d0/runtime-preflight.json", {"blocked_cases": blocked_runtime})
        workers = settings.get("d1_case_workers", 1) if deployment_profile in {None, "local"} else 1

        def eligible(record):
            case_id = record["case_id"]
            return (can_parallelize_d1(record) and case_id not in isolated_core_cases
                    and case_id not in blocked_runtime and case_id not in reused_rows)

        def check_source():
            current = fingerprint(repo)
            if any(current.get(key) != provenance.get(key) for key in
                   ("head", "test_assets_sha256", "tracked_product_diff_sha256", "untracked_product_sha256")) or \
                    config_fingerprint(home) != provenance["config_sha256"]:
                raise RuntimeError("Product source, test assets or machine config changed during batch")

        def run_wave(wave):
            return run_case_wave(wave, repo, home, directory, settings, dict(env, NEXENT_D1_PARALLEL_WORKER="1"))

        for stage in STAGES:
            state["stages"][stage] = "RUNNING"
            save(directory / "status.json", state)
            stage_records = [item for item in records if item["stage"] == stage]
            if stage == "D5":
                trailing_cases = {"PERF-02": 1, "DB-MIGRATION-D5-001": 2}
                stage_records.sort(key=lambda item: trailing_cases.get(item["case_id"], 0))
            for record, completed_worker in dispatch_stage(stage_records, workers=workers, eligible=eligible,
                                                          check_source=check_source, run_wave=run_wave):
                case_id = record["case_id"]
                case_started_at = now()
                case_started_clock = time.monotonic()
                reused = reused_rows.get(case_id)
                phase, sources = None, []
                if record.get("asset_blocked"):
                    phase, sources = "ASSET_VALIDATION", ["asset-validation.json"]
                    codes = [issue["code"] for issue in (validation_report or {}).get("issues", [])
                             if issue.get("case_id") == case_id and issue.get("severity") == "CASE_BLOCKED"]
                    reason = "Case execution asset is missing or invalid; inspect asset-validation.json"
                    if codes:
                        reason += " (" + ", ".join(sorted(set(codes))) + ")"
                    row = {"case_id": case_id, "stage": stage, "result": "BLOCKED",
                           "reason": reason,
                           "acceptance_status": "INCOMPLETE", "evidence": ["asset-validation.json"]}
                    save(directory / "cases" / case_id / "receipt.json", row)
                elif case_id in isolated_core_cases and record["status"] == "active":
                    receipt = f"cases/{case_id}/receipt.json"
                    phase, sources = "DEPLOYMENT_PROFILE", [receipt]
                    row = {"case_id": case_id, "stage": stage, "result": "BLOCKED_BY_DEPENDENCY",
                           "reason": ISOLATED_CORE_REASON, "acceptance_status": "INCOMPLETE", "evidence": [receipt]}
                    save(directory / receipt, row)
                elif reused:
                    row = reused
                    if record["status"] == "active" and record.get("execution"):
                        save(directory / "cases" / case_id / "receipt.json", {
                            "case_id": case_id, "stage": record["stage"], "result": row["result"],
                            "cleanup_exit_code": 0, "reused_from": row["reused_from"]})
                elif case_id in blocked_runtime:
                    phase, sources = "RUNTIME_PREFLIGHT", ["d0/runtime-preflight.json"]
                    if case_id in blocked_assets:
                        phase = "STATIC_ASSET_PREFLIGHT"
                        sources.insert(0, "d0/static-assets.json")
                    row = {"case_id": case_id, "stage": stage, "result": "BLOCKED",
                           "reason": "; ".join(blocked_runtime[case_id]),
                           "acceptance_status": "INCOMPLETE", "evidence": [f"cases/{case_id}/receipt.json"]}
                    save(directory / "cases" / case_id / "receipt.json", row)
                elif record["status"] != "active" or not record["execution"]:
                    result = {"retired": "RETIRED", "skipped_by_policy": "SKIPPED_BY_POLICY"}.get(record["status"], "BLOCKED")
                    row = {"case_id": case_id, "stage": stage, "result": result, "reason": record["status"], "evidence": []}
                    phase, sources = "CASE_PLAN", ["plan.json"]
                else:
                    case_dir = directory / "cases" / case_id
                    if completed_worker is None:
                        command, log, timeout = case_worker_command(record, home, directory, settings)
                        case_env = ops_runtime.case_environment(case_id, env) if ops_runtime is not None else env
                        with case_worker_environment(record, case_env) as worker_env:
                            code = logged(command, repo, worker_env, log, timeout)
                    else:
                        code, case_started_at, duration = completed_worker
                    receipt = case_dir / "receipt.json"
                    row = json.loads(receipt.read_text(encoding="utf-8")) if receipt.exists() else {
                        "case_id": case_id, "stage": stage, "result": "TIMEOUT" if code == 124 else "AUTOMATION_ERROR",
                        "reason": "Worker ended without a terminal receipt; inspect asset registry before retry",
                        "evidence": [f"logs/{case_id}.log"]}
                    if code and row["result"] == "PASS":
                        row["result"] = "AUTOMATION_ERROR"
                    row["evidence"] = [f"cases/{case_id}", f"logs/{case_id}.log"]
                    if row["result"] in BLOCKED_RESULTS:
                        phase = row.get("blocked_phase")
                        if phase not in ("CASE_PREPARATION", "TEST_EXECUTION"):
                            phase = "CASE_WORKER"
                        sources = [f"cases/{case_id}/receipt.json", f"cases/{case_id}/status.json",
                                   f"cases/{case_id}/runtime/preparation-failure.json"]
                        sources.extend(path.relative_to(directory).as_posix()
                                       for path in sorted((case_dir / "logs").glob("prepare-*.log")))
                        if phase == "TEST_EXECUTION":
                            sources.extend(path.relative_to(directory).as_posix()
                                           for path in sorted(case_dir.glob("step-*.log")))
                rows.append(row)
                attribution = ownership_by_case[case_id]
                row.update(git_last_modifier=attribution["git_last_modifier"], responsibility=attribution["responsibility"])
                row.setdefault("executed_at", case_started_at)
                row.setdefault("duration_seconds", round(
                    time.monotonic() - case_started_clock if completed_worker is None else duration, 3))
                definition_path = repo / "test-e2e/cases" / case_id / "case.yaml"
                definition = {}
                if definition_path.is_file():
                    case_definition = yaml.safe_load(definition_path.read_text(encoding="utf-8"))
                    definition = case_definition.get("case", {})
                    row.update(title=definition.get("title", ""), feature_id=definition.get("feature_id", ""),
                               module=case_definition.get("module", ""))
                if phase and row["result"] in BLOCKED_RESULTS:
                    record_block_diagnostic(directory, row, record, definition, phase, sources, env)
                save(directory / "progress.json", {"finished": len(rows), "planned": len(records), "last_case": case_id})
                with (directory / "results.journal.jsonl").open("a", encoding="utf-8") as output:
                    output.write(json.dumps(row, ensure_ascii=False) + "\n")
                print(f"{len(rows)}/{len(records)} {case_id}: {row['result']}" +
                      (" (reused)" if reused else ""), flush=True)
                if on_result is not None:
                    on_result(dict(row))
            state["stages"][stage] = "COMPLETE"
        current = fingerprint(repo)
        if any(current.get(key) != provenance.get(key) for key in
               ("head", "test_assets_sha256", "tracked_product_diff_sha256", "untracked_product_sha256")) or \
                config_fingerprint(home) != provenance["config_sha256"]:
            raise RuntimeError("Source or machine config changed before finalization")
    except KeyboardInterrupt:
        error = "Interrupted"
    except Exception as exc:
        error = str(exc) if isinstance(exc, RuntimeError) else type(exc).__name__
    finally:
        if deployment_profile == "tfp":
            for record in records:
                case_dir = directory / "cases" / record["case_id"]
                if (case_dir / "receipt.json").exists() or not (case_dir / "runtime/resolved-assets.yaml").is_file():
                    continue
                cleanup_env = dict(env, RESULT_DIR=str(case_dir), PYTHONPATH=os.pathsep.join(
                    [str(repo / "test-e2e/infra/automation"), env.get("PYTHONPATH", "")]))
                try:
                    cleanup = registered_cleanup(repo, case_dir, cleanup_env,
                                                 min(120, settings["command_timeout_seconds"]), logged, force=True)
                except Exception:
                    cleanup = 2
                if cleanup:
                    error = error or "TFP worker stopped before owned asset cleanup could complete"
        if ops_runtime is not None:
            try:
                if not ops_runtime.cleanup():
                    error = error or "Ops monitoring runtime cleanup failed; inspect ops-monitoring/cleanup-record.json"
            except Exception as exc:
                error = error or f"Ops monitoring runtime cleanup failed: {type(exc).__name__}"
        summary = finalize(directory, report_records, rows, error, environment=env)
        for stage, status in state["stages"].items():
            if status in {"PENDING", "RUNNING"}:
                state["stages"][stage] = "NOT_EXECUTED" if status == "PENDING" else "INTERRUPTED"
        state["stages"]["D6"] = "COMPLETE"
        state.update(status=summary["status"], finished_at=now(), error=error)
        save(directory / "status.json", state)
        save(home / "reports/repository-latest.json", {"batch": str(directory), "status": summary["status"]})
        signal.signal(signal.SIGTERM, previous_handler)
    if daily and publish_latest and summary["execution_complete"] and summary["d6_complete"]:
        try:
            from suite_publish import publish_latest as publish_complete_batch
            sharing = publish_complete_batch(directory, home, env)
        except Exception as exc:
            sharing = {"status": "FAILED", "batch_id": directory.name, "error_type": type(exc).__name__}
            try:
                save(home / "state/report-publications" / directory.name / "receipt.json", sharing)
            except OSError:
                print("Publication failed; could not save local publication receipt", flush=True)
        try:
            render_report(directory, report_records, rows, summary, sharing=sharing, environment=env)
        except OSError:
            # Keep the previously finalized report and continue the existing notification path.
            print("Could not refresh publication status in the finalized report", flush=True)
    if daily and settings.get("notify"):
        from suite_notify import send_report
        send_report(directory, env)
    return 0 if summary["status"] == "PASSED" else 1


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("plan", "doctor", "bootstrap", "run", "daily", "resume", "worker"))
    parser.add_argument("--test-home", type=Path, required=True)
    parser.add_argument("--case", action="append")
    parser.add_argument("--stage", action="append", choices=STAGES)
    parser.add_argument("--feature", action="append")
    parser.add_argument("--change")
    parser.add_argument("--execute", action="store_true", help="Actually run tests or install dependencies")
    parser.add_argument("--live", action="store_true", help="Doctor: probe configured local HTTP services")
    parser.add_argument("--full", action="store_true", help="Doctor: include optional Case dependencies in diagnostics")
    parser.add_argument("--batch-dir", type=Path, help="Existing local batch directory for resume")
    args = parser.parse_args(argv)
    repo, home = repository_root(), args.test_home.resolve()
    if home == repo or home.is_relative_to(repo) or repo.is_relative_to(home):
        parser.error("Test home must be outside, and must not contain, the Git checkout")
    try:
        settings = config(repo, home)
        if args.mode == "bootstrap":
            from bootstrap_runtime import main as bootstrap_main
            return bootstrap_main(["--test-home", str(home)] + (["--execute"] if args.execute else []))
        if args.mode == "resume":
            if not args.batch_dir or args.case or args.stage or args.feature or args.change:
                parser.error("Resume requires --batch-dir and does not accept Case selectors")
            with (BatchLock(home / "state/daily.lock") if args.execute else nullcontext()):
                issues, registry = inspect(repo)
                if issues:
                    raise ValueError(f"Invalid test assets: {len(issues)} binding issues")
                resume = prepare_resume(repo, home, args.batch_dir, settings, registry["cases"])
                records = resume["records"]
                if not args.execute:
                    print(json.dumps({"mode": "resume", "execution_requested": False,
                                      "source": str(resume["source"]), "planned": len(records),
                                      "reused": len(resume["rows"]), "remaining": len(records) - len(resume["rows"])},
                                     ensure_ascii=False, indent=2))
                    return 0
                problems = doctor(repo, home, records, common_only=True)
                if problems:
                    print(json.dumps({"ready": False, "problems": problems}, ensure_ascii=False, indent=2))
                    return 2
                return execute(repo, home, records, settings, resume=resume)
        records = selection(repo, args, daily=args.mode in {"daily", "doctor"}, worker=args.mode == "worker")
        if args.mode == "worker":
            if not args.batch_dir or len(records) != 1:
                parser.error("Worker requires one Case and a batch directory")
            directory = args.batch_dir.resolve()
            if not directory.is_relative_to(home / "runs/repository-daily"):
                parser.error("Worker batch path escapes local batch root")
            settings = json.loads((directory / "pipeline.json").read_text(encoding="utf-8"))
            return worker(repo, home, records[0], directory / "cases" / records[0]["case_id"], settings)
        if args.mode == "doctor":
            problems = doctor(repo, home, records, live=args.live, common_only=not args.full)
            print(json.dumps({"ready": not problems, "problems": problems}, ensure_ascii=False, indent=2))
            return 2 if problems else 0
        if args.mode == "plan" or not args.execute:
            from deployment_exceptions import catalog, groups
            scope = {}
            if args.mode in {"daily", "plan"} and not (args.case or args.stage or args.feature or args.change):
                records, scope = docker_plan(repo, records)
            print(json.dumps({"mode": args.mode, "execution_requested": False, "cases": len(records), "execution_scope": scope,
                              "deployment_groups": {key: [r["case_id"] for r in group]
                                                    for key, group in groups(
                                                        records, catalog(repo), shared=args.mode == "daily" or len(records) > 1
                                                    ).items()},
                              "stages": dict(Counter(record["stage"] for record in records)),
                              "statuses": dict(Counter(record["status"] for record in records)),
                              "online_cases_without_preparation_declaration": sum(
                                  record["stage"] != "D1" and record["status"] == "active" and bool(record["execution"])
                                  and not record["execution"].get("preparation") for record in records),
                              "case_ids": [record["case_id"] for record in records]}, ensure_ascii=False, indent=2))
            return 0
        if args.mode == "daily" and (args.case or args.stage or args.feature or args.change):
            parser.error("Daily must use the full registry; select cases with run")
        problems = doctor(repo, home, records, common_only=True)
        if problems:
            print(json.dumps({"ready": False, "problems": problems}, ensure_ascii=False, indent=2))
            return 2
        with BatchLock(home / "state/daily.lock"):
            return execute(repo, home, records, settings, daily=args.mode == "daily")
    except RuntimeError as exc:
        print(str(exc), file=sys.stderr)
        return 3 if str(exc) == "another daily run is active" else 2
    except (ValueError, OSError) as exc:
        print(f"Configuration error: {type(exc).__name__}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
