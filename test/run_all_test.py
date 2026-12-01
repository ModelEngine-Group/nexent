# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
import importlib.util
import logging
import os
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from tempfile import TemporaryDirectory
from xml.etree import ElementTree


logger = logging.getLogger("run_all_test")
logger.setLevel(logging.INFO)
console_handler = logging.StreamHandler()
console_handler.setLevel(logging.INFO)
console_handler.setFormatter(logging.Formatter("%(message)s"))
logger.addHandler(console_handler)

# These files have been verified to share a pytest process and produce the same
# results and branch coverage as separate invocations.
_BATCHABLE_TEST_FILES = frozenset(
    f"test/backend/consts/test_{name}.py"
    for name in (
        "a2a_models",
        "agent",
        "error_code",
        "error_message",
        "evaluation_report_labels",
        "evaluation_set_limits",
        "external_memory_consts",
        "knowledge_scope_models",
        "similarity_threshold_config",
        "tool_labels",
        "tool_validation_language",
        "workbench_deployment_defaults",
    )
)


def _has_module(module_name: str) -> bool:
    return importlib.util.find_spec(module_name) is not None


def check_required_packages() -> None:
    required = {
        "pytest_cov": "pytest-cov",
        "coverage": "coverage",
        "pytest_asyncio": "pytest-asyncio",
    }
    missing_packages = [package for module, package in required.items() if not _has_module(module)]
    if missing_packages:
        logger.error("Missing required packages: %s", ", ".join(missing_packages))
        logger.error("Please install them using: uv pip install %s", " ".join(missing_packages))
        sys.exit(1)
    logger.info("All required packages are available")


def _worker_count(total_files: int) -> int:
    raw_workers = os.environ.get("NEXENT_PYTEST_WORKERS", "").strip().lower()
    if not raw_workers:
        return max(1, min(os.cpu_count() or 1, total_files))
    if raw_workers in {"0", "false", "none", "off"}:
        return 1
    try:
        return max(1, min(int(raw_workers), total_files))
    except ValueError:
        logger.warning("Invalid NEXENT_PYTEST_WORKERS=%s; falling back to serial", raw_workers)
        return 1


def _file_timeout_seconds() -> int:
    raw_timeout = os.environ.get("NEXENT_PYTEST_FILE_TIMEOUT", "600").strip()
    if raw_timeout in {"", "0", "false", "none", "off"}:
        return 0
    try:
        return max(1, int(raw_timeout))
    except ValueError:
        logger.warning("Invalid NEXENT_PYTEST_FILE_TIMEOUT=%s; falling back to 600 seconds", raw_timeout)
        return 600


def _target_paths(project_root: Path) -> list[Path]:
    raw_targets = os.environ.get("NEXENT_PYTEST_TARGETS")
    if raw_targets:
        return [(project_root / target).resolve() for target in raw_targets.split()]
    return [
        project_root / "test" / "backend",
        project_root / "test" / "sdk",
        project_root / "test" / "ext_components",
    ]


def _collect_test_files(project_root: Path) -> list[Path]:
    test_files: list[Path] = []
    for target in _target_paths(project_root):
        if target.is_file():
            test_files.append(target)
            continue
        if target.is_dir():
            test_files.extend(sorted(target.rglob("test_*.py")))
        else:
            logger.warning("Test target not found: %s", target)
    return sorted({path.resolve() for path in test_files})


def _test_file_groups(test_files: list[Path], project_root: Path) -> list[list[tuple[int, Path]]]:
    groups = []
    batch = []
    for index, path in enumerate(test_files):
        indexed_file = (index, path)
        if path.relative_to(project_root).as_posix() in _BATCHABLE_TEST_FILES:
            batch.append(indexed_file)
        else:
            groups.append([indexed_file])
    if batch:
        groups.append(batch)
    return sorted(groups, key=lambda group: group[0][0])


def _coverage_command(*args: str) -> list[str]:
    cmd = [sys.executable, "-m", "coverage"]
    cmd.extend(args)
    return cmd


def _coverage_env(project_root: Path) -> dict[str, str]:
    env = os.environ.copy()
    cov_config = project_root / "test" / ".coveragerc"
    if cov_config.exists():
        env["COVERAGE_RCFILE"] = str(cov_config)
    return env


def _run_pytest(
    *,
    test_paths: list[str],
    project_root: Path,
    backend_source: Path,
    sdk_source: Path,
    coverage_file: Path,
    timeout_seconds: int,
    report_path: Path | None = None,
) -> dict:
    cov_config = project_root / "test" / ".coveragerc"
    cmd = [
        sys.executable,
        "-m",
        "pytest",
        *test_paths,
        "-q",
        f"--cov={backend_source}",
        f"--cov={sdk_source}",
        "--cov-report=",
        "--cov-branch",
        "--disable-warnings",
    ]
    if cov_config.exists():
        cmd.append("--cov-config=test/.coveragerc")
    if report_path is not None:
        cmd.extend((
            f"--junitxml={report_path}",
            "-o", "junit_family=xunit1",
            "-o", "junit_duration_report=total",
        ))

    env = os.environ.copy()
    path_separator = ";" if sys.platform == "win32" else ":"
    env["PYTHONPATH"] = f"{project_root}{path_separator}{env.get('PYTHONPATH', '')}"
    env["COVERAGE_FILE"] = str(coverage_file)
    if cov_config.exists():
        env["COVERAGE_PROCESS_START"] = str(cov_config)

    try:
        result = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
            timeout=timeout_seconds or None,
        )
    except subprocess.TimeoutExpired as exc:
        stdout = exc.stdout or ""
        stderr = exc.stderr or ""
        if isinstance(stdout, bytes):
            stdout = stdout.decode(errors="replace")
        if isinstance(stderr, bytes):
            stderr = stderr.decode(errors="replace")
        return {
            "returncode": 124,
            "stdout": stdout,
            "stderr": stderr + f"\nTimed out after {timeout_seconds} seconds\n",
        }
    return {
        "returncode": result.returncode,
        "stdout": result.stdout,
        "stderr": result.stderr,
    }


def _run_test_file(
    *,
    index: int,
    test_file: Path,
    project_root: Path,
    backend_source: Path,
    sdk_source: Path,
    coverage_dir: Path,
    timeout_seconds: int,
) -> dict:
    rel_path = test_file.relative_to(project_root).as_posix()
    result = _run_pytest(
        test_paths=[rel_path],
        project_root=project_root,
        backend_source=backend_source,
        sdk_source=sdk_source,
        coverage_file=coverage_dir / f".coverage.{index}",
        timeout_seconds=timeout_seconds,
    )
    return {"file": rel_path, **result}


def _read_batch_results(report_path: Path, test_paths: list[str], stdout: str) -> list[dict] | None:
    # JUnit represents xfail as a skip and non-strict xpass as a pass.
    if re.search(r"\b\d+ (?:xfailed|xpassed)\b", _test_summary_line(stdout)):
        return None

    counts = {path: {"passed": 0, "skipped": 0} for path in test_paths}
    durations = dict.fromkeys(test_paths, 0.0)
    paths_by_location = {path.removeprefix("test/"): path for path in test_paths}
    try:
        for case in ElementTree.parse(report_path).iter("testcase"):
            location = Path(case.attrib["file"]).as_posix().removeprefix("test/")
            path = paths_by_location[location]
            if case.find("failure") is not None or case.find("error") is not None:
                return None
            status = "skipped" if case.find("skipped") is not None else "passed"
            counts[path][status] += 1
            durations[path] += float(case.attrib["time"])
    except (OSError, ElementTree.ParseError, KeyError, ValueError):
        return None

    if any(not any(file_counts.values()) for file_counts in counts.values()):
        return None
    batch_counts = _parse_test_counts({"returncode": 0, "stdout": stdout})
    if any(sum(file_counts[status] for file_counts in counts.values()) != batch_counts[status]
           for status in ("passed", "skipped")):
        return None

    results = []
    for path in test_paths:
        labels = ", ".join(f"{count} {status}" for status, count in counts[path].items() if count)
        results.append({
            "file": path,
            "returncode": 0,
            "stdout": f"{labels} in {durations[path]:.2f}s (batched case time)\n",
            "stderr": "",
        })
    return results


def _run_test_group(
    group: list[tuple[int, Path]],
    *,
    project_root: Path,
    backend_source: Path,
    sdk_source: Path,
    coverage_dir: Path,
    timeout_seconds: int,
) -> list[dict]:
    pytest_options = {
        "project_root": project_root,
        "backend_source": backend_source,
        "sdk_source": sdk_source,
        "timeout_seconds": timeout_seconds,
    }
    if len(group) > 1:
        test_paths = [path.relative_to(project_root).as_posix() for _, path in group]
        with TemporaryDirectory(dir=coverage_dir, prefix=".pytest-batch-") as batch_dir_name:
            batch_dir = Path(batch_dir_name)
            coverage_file = batch_dir / f".coverage.batch.{group[0][0]}"
            report_path = batch_dir / "junit.xml"
            result = _run_pytest(
                test_paths=test_paths,
                coverage_file=coverage_file,
                report_path=report_path,
                **pytest_options,
            )
            if result["returncode"] == 0 and coverage_file.is_file():
                batch_results = _read_batch_results(report_path, test_paths, result["stdout"])
                if batch_results is not None:
                    coverage_file.replace(coverage_dir / coverage_file.name)
                    for fragment in batch_dir.glob(f"{coverage_file.name}.*"):
                        fragment.replace(coverage_dir / fragment.name)
                    logger.info("Pytest batch (%s files) | %s", len(group), _test_summary_line(result["stdout"]))
                    return batch_results

        logger.warning(
            "Pytest batch did not produce a usable result (exit %s). Retrying %s files separately.\n%s\n%s",
            result["returncode"], len(group), result["stdout"][-4000:], result["stderr"][-2000:],
        )

    return [
        _run_test_file(index=index, test_file=path, coverage_dir=coverage_dir, **pytest_options)
        for index, path in group
    ]


def _test_summary_line(stdout: str) -> str:
    return next(
        (line.strip() for line in reversed(stdout.splitlines())
         if " in " in line and any(word in line for word in (" passed", " failed", " error", " skipped"))),
        "",
    )


def _parse_test_counts(result: dict) -> dict[str, int]:
    counts = {"total": 0, "passed": 0, "failed": 0, "skipped": 0}
    summary = _test_summary_line(result["stdout"])
    if summary:
        for key in ("passed", "failed", "skipped"):
            match = re.search(rf"(\d+)\s+{key}\b", summary)
            if match:
                counts[key] = int(match.group(1))
        error_match = re.search(r"(\d+)\s+errors?\b", summary)
        if error_match:
            counts["failed"] += int(error_match.group(1))
        counts["total"] = counts["passed"] + counts["failed"] + counts["skipped"]

    if result["returncode"] != 0 and counts["failed"] == 0:
        counts["failed"] = 1
        counts["total"] = counts["passed"] + counts["failed"] + counts["skipped"]
    return counts


def _print_file_result(result: dict) -> None:
    summary = _test_summary_line(result["stdout"]) or "execution failed"
    status = "PASS" if result["returncode"] == 0 else "FAIL"
    counts = _parse_test_counts(result)
    if result["returncode"] == 0 and counts["skipped"] and not counts["passed"]:
        status = "SKIP"
    logger.info("%-60s %s | %s", result["file"], status, summary)


def _print_test_summary(results: list[dict]) -> None:
    total_tests = 0
    passed_tests = 0
    failed_tests = 0
    skipped_tests = 0

    logger.info("\n%s", "=" * 60)
    logger.info("Test Summary")
    logger.info("=" * 60)
    for result in sorted(results, key=lambda item: item["file"]):
        status = "PASSED" if result["returncode"] == 0 else "FAILED"
        counts = _parse_test_counts(result)
        if result["returncode"] == 0 and counts["skipped"] and not counts["passed"]:
            status = "SKIPPED"
        logger.info("%s - %s", status, result["file"])
        total_tests += counts["total"]
        passed_tests += counts["passed"]
        failed_tests += counts["failed"]
        skipped_tests += counts["skipped"]

    executed_tests = passed_tests + failed_tests
    pass_rate = (passed_tests / executed_tests * 100) if executed_tests else 0
    logger.info("\nTest Results:")
    logger.info("  Total Tests: %s", total_tests)
    logger.info("  Passed: %s", passed_tests)
    logger.info("  Failed: %s", failed_tests)
    logger.info("  Skipped: %s", skipped_tests)
    logger.info("  Pass Rate: %.1f%%", pass_rate)


def generate_error_report(results: list[dict]) -> None:
    failed_results = [result for result in results if result["returncode"] != 0]
    if not failed_results:
        return

    logger.info("\n%s", "=" * 60)
    logger.info("Test Error Report")
    logger.info("=" * 60)
    for index, result in enumerate(failed_results, start=1):
        output = "\n".join(part for part in (result["stdout"], result["stderr"]) if part)
        logger.info("\n%s. File: %s", index, result["file"])
        logger.info("-" * 40)

        error_lines: list[str] = []
        capture_error = False
        for line in output.splitlines():
            stripped = line.strip()
            if stripped.startswith("=") and ("ERROR" in line or "FAIL" in line):
                capture_error = True
                error_lines.append(line)
            elif stripped.startswith("=== short test summary"):
                error_lines.append(line)
                break
            elif capture_error:
                error_lines.append(line)

        if not error_lines:
            capture_traceback = False
            for line in output.splitlines():
                if "Traceback" in line:
                    capture_traceback = True
                if capture_traceback:
                    error_lines.append(line)
                    if len(error_lines) > 15:
                        error_lines.append("... (truncated) ...")
                        break

        if not error_lines:
            output_lines = output.splitlines()
            error_lines = output_lines[-10:] if len(output_lines) > 10 else output_lines

        for line in error_lines:
            logger.info(line)

    logger.info("\n%s", "=" * 60)
    logger.info("Total failed test files: %s", len(failed_results))
    logger.info("=" * 60)


def _combine_coverage(current_dir: Path, project_root: Path) -> bool:
    coverage_data_file = current_dir / ".coverage"
    for path in (coverage_data_file,):
        if path.exists():
            path.unlink()

    combine_cmd = _coverage_command(
        "combine",
        "--data-file",
        str(coverage_data_file),
        str(current_dir),
    )
    coverage_env = _coverage_env(project_root)
    combine = subprocess.run(
        combine_cmd,
        cwd=project_root,
        env=coverage_env,
        text=True,
        encoding="utf-8",
        errors="replace",
        capture_output=True,
    )
    if combine.returncode != 0:
        logger.error("Coverage combine failed:\n%s\n%s", combine.stdout, combine.stderr)
        return False
    logger.info("Coverage data combined: %s", coverage_data_file)
    return True


def _report_coverage(current_dir: Path) -> bool:
    coverage_data_file = current_dir / ".coverage"
    cov_config = current_dir / ".coveragerc"
    try:
        import coverage

        cov = coverage.Coverage(
            data_file=str(coverage_data_file),
            config_file=str(cov_config) if cov_config.exists() else True,
        )
        cov.load()
        xml_file = current_dir / "coverage.xml"
        total_coverage = cov.xml_report(outfile=str(xml_file))
        logger.info("\nTotal Coverage: %.1f%%", total_coverage)
        logger.info("XML coverage report generated: %s", xml_file)
    except Exception as exc:
        logger.error("Coverage report failed: %s", exc)
        return False
    return True


def run_tests() -> bool:
    current_dir = Path(__file__).resolve().parent
    project_root = current_dir.parent
    backend_source = project_root / "backend"
    sdk_source = project_root / "sdk"

    os.chdir(project_root)
    check_required_packages()

    test_files = _collect_test_files(project_root)
    if not test_files:
        logger.error("No test files found")
        return False

    for coverage_artifact in [current_dir / ".coverage", *current_dir.glob(".coverage.*")]:
        if coverage_artifact.exists():
            coverage_artifact.unlink()
    coverage_xml = current_dir / "coverage.xml"
    if coverage_xml.exists():
        coverage_xml.unlink()

    groups = _test_file_groups(test_files, project_root)
    workers = _worker_count(len(groups))
    timeout_seconds = _file_timeout_seconds()
    logger.info("Found %s test files", len(test_files))
    logger.info("Running with %s file worker(s)", workers)
    if timeout_seconds:
        logger.info("Per-file timeout: %s seconds", timeout_seconds)

    results: list[dict] = []
    with ThreadPoolExecutor(max_workers=workers) as executor:
        futures = [
            executor.submit(
                _run_test_group,
                group,
                project_root=project_root,
                backend_source=backend_source,
                sdk_source=sdk_source,
                coverage_dir=current_dir,
                timeout_seconds=timeout_seconds,
            )
            for group in groups
        ]
        for future in as_completed(futures):
            for result in future.result():
                results.append(result)
                _print_file_result(result)

    _print_test_summary(results)
    failed = [result for result in results if result["returncode"] != 0]
    if failed:
        logger.error("\nFailed test files: %s", len(failed))
        for result in failed[:10]:
            logger.error("\n%s\n%s\n%s", result["file"], result["stdout"][-4000:], result["stderr"][-2000:])
        generate_error_report(results)

    coverage_ok = _combine_coverage(current_dir, project_root)
    if coverage_ok:
        coverage_ok = _report_coverage(current_dir)
    return not failed and coverage_ok


if __name__ == "__main__":
    sys.exit(0 if run_tests() else 1)
