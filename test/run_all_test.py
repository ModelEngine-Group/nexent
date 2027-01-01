# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
import argparse
import importlib.util
import json
import logging
import os
import re
import subprocess
import sys
import sysconfig
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter


logger = logging.getLogger("run_all_test")
logger.setLevel(logging.INFO)
console_handler = logging.StreamHandler()
console_handler.setLevel(logging.INFO)
console_handler.setFormatter(logging.Formatter("%(message)s"))
logger.addHandler(console_handler)

_PYTEST_PLUGINS = ("pytest_cov", "asyncio", "anyio", "pytest_mock")


def _has_module(module_name: str) -> bool:
    return importlib.util.find_spec(module_name) is not None


def check_required_packages() -> None:
    required = {
        "anyio": "anyio",
        "pytest_cov": "pytest-cov",
        "coverage": "coverage",
        "pytest_asyncio": "pytest-asyncio",
        "pytest_mock": "pytest-mock",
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
        return max(1, min(8, os.cpu_count() or 1, total_files))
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


def _target_paths(project_root: Path, *, allow_override: bool) -> list[Path]:
    raw_targets = os.environ.get("NEXENT_PYTEST_TARGETS") if allow_override else None
    if raw_targets:
        return [(project_root / target).resolve() for target in raw_targets.split()]
    return [
        project_root / "test" / "backend",
        project_root / "test" / "sdk",
        project_root / "test" / "ext_components",
    ]


def _collect_test_files(project_root: Path, *, allow_override: bool = True) -> list[Path]:
    test_files: list[Path] = []
    for target in _target_paths(project_root, allow_override=allow_override):
        if target.is_file():
            test_files.append(target)
            continue
        if target.is_dir():
            test_files.extend(sorted(target.rglob("test_*.py")))
        else:
            logger.warning("Test target not found: %s", target)
    return sorted({path.resolve() for path in test_files})


def _module_registry(project_root: Path) -> dict:
    return json.loads((project_root / "test" / "ut_modules.json").read_text(encoding="utf-8"))


def _module_test_files(project_root: Path) -> dict[str, list[Path]]:
    """Partition the complete traditional UT inventory using the CI module registry."""
    registry = _module_registry(project_root)["modules"]
    remaining = set(_collect_test_files(project_root, allow_override=False))
    inventory = remaining.copy()
    modules = {}
    for module, targets in registry.items():
        if not re.fullmatch(r"[a-z][a-z0-9-]*", module):
            raise ValueError(f"Invalid UT module name: {module}")
        files = set()
        for target in targets:
            path = (project_root / target).resolve()
            candidates = {path} if path.is_file() else {entry.resolve() for entry in path.rglob("test_*.py")}
            if not candidates or not candidates <= inventory:
                raise ValueError(f"UT module {module} has an empty or invalid target: {target}")
            duplicates = candidates - remaining
            if duplicates:
                repeated = ", ".join(str(path.relative_to(project_root)) for path in sorted(duplicates))
                raise ValueError(f"UT files assigned more than once: {repeated}")
            remaining.difference_update(candidates)
            files.update(candidates)
        if not files:
            raise ValueError(f"UT module {module} has no test files")
        modules[module] = sorted(files)
    if remaining or not modules:
        unassigned = ", ".join(str(path.relative_to(project_root)) for path in sorted(remaining))
        raise ValueError(f"UT module registry has unassigned test files or no jobs: {unassigned}")
    return modules


def _impacted_modules(changed_paths: list[str], registry: dict) -> set[str]:
    all_modules = set(registry["modules"])
    for source, modules in registry["source_paths"].items():
        if not modules or not set(modules) <= all_modules:
            raise ValueError(f"UT impact rule for {source} has an invalid module list")

    selected = set()
    for name in changed_paths:
        path = Path(name)
        if path.parent.as_posix() == ".github/workflows" and path.name != "auto-unit-test.yml" and not (
            path.name.startswith("docker-build-push-")
        ):
            continue
        # Keep the exemption narrow: Python branding tests read other frontend/public assets.
        if path.is_relative_to("frontend/components/model") and path.suffix == ".tsx":
            continue
        if name in {
            "frontend/lib/modelSamplingParameters.ts",
            "frontend/public/locales/en/common.json",
            "frontend/public/locales/zh/common.json",
        }:
            continue
        if path.is_relative_to("frontend/tests/component") and path.suffix in {".mjs", ".ts", ".tsx"}:
            continue

        affected = set()
        if path.name != "conftest.py":
            for source, modules in registry["source_paths"].items():
                if path.is_relative_to(source):
                    affected.update(modules)
            if path.match("test_*.py"):
                for module, targets in registry["modules"].items():
                    if any(path.is_relative_to(target) for target in targets):
                        affected.add(module)
        if not affected:
            logger.info("Running full UT because no isolated rule covers %s", name)
            return all_modules
        selected.update(affected)
    return selected


def _pr_changes(project_root: Path) -> list[str]:
    changed = subprocess.check_output(
        ["git", "diff", "--no-renames", "--name-only", "-z", "HEAD^1", "HEAD", "--"], cwd=project_root,
    )
    return [os.fsdecode(path) for path in changed.split(b"\0") if path]


def _ci_plan(
    project_root: Path, *, pr_diff: bool, single_job: bool, baseline: Path | None = None,
) -> dict:
    if single_job:
        return {"mode": "full", "modules": ["all"], "artifact_name": "ut-module-all"}

    modules = _module_test_files(project_root)
    selected = set(modules)
    if pr_diff:
        try:
            paths = _pr_changes(project_root)
        except subprocess.CalledProcessError:
            logger.warning("Running full UT because the pull request diff is unavailable")
        else:
            selected = _impacted_modules(paths, _module_registry(project_root))
            if selected and selected != set(modules):
                try:
                    snapshot = json.loads(baseline.read_text(encoding="utf-8")) if baseline else None
                except (OSError, ValueError):
                    snapshot = None
                if not isinstance(snapshot, dict) or set(snapshot) != set(modules) or any(
                    not isinstance(sources, list) or not all(isinstance(source, str) for source in sources)
                    for sources in snapshot.values()
                ):
                    logger.info("Running full UT because the tested base has no complete per-module snapshot")
                    selected = set(modules)
                else:
                    changed = set(paths)
                    for module, sources in snapshot.items():
                        if changed.intersection(sources):
                            selected.add(module)

    ordered = sorted((module for module in modules if module in selected), key=lambda module: -len(modules[module]))
    mode = "skip" if not ordered else "full" if selected == set(modules) else "selected"
    logger.info("UT plan (%s): %s", mode, ", ".join(ordered) or "no modules")
    return {
        "mode": mode,
        "modules": ordered,
        "artifact_name": f"ut-module-{ordered[0]}" if len(ordered) == 1 else "",
    }


def _module_receipts(artifacts: Path, modules: dict[str, list[Path]]) -> dict[str, dict]:
    expected = {f"ut-module-{module}" for module in modules}
    actual = {path.name for path in artifacts.glob("ut-module-*") if path.is_dir()}
    if actual != expected:
        raise ValueError(
            f"UT module artifacts differ: missing {sorted(expected - actual)}, extra {sorted(actual - expected)}"
        )
    return {
        module: json.loads((artifacts / f"ut-module-{module}" / "receipt.json").read_text(encoding="utf-8"))
        for module in modules
    }


def _common_coverage_version(receipts: dict[str, dict]) -> str:
    versions = {receipt["coverage_version"] for receipt in receipts.values()}
    if len(versions) != 1:
        raise ValueError(f"UT modules used different coverage versions: {sorted(versions)}")
    version = versions.pop()
    if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", version):
        raise ValueError(f"Invalid coverage version: {version}")
    return version


def _test_batches(project_root: Path, test_files: list[Path]) -> list[tuple[Path, ...]]:
    if os.environ.get("NEXENT_PYTEST_BATCHES") != "1" or os.environ.get("PYTEST_ADDOPTS"):
        return [(path,) for path in test_files]

    manifest = project_root / "test" / "ut_batches.json"
    approved = json.loads(manifest.read_text(encoding="utf-8"))
    remaining = set(test_files)
    batches = []
    for directory, groups in approved.items():
        for names in groups:
            compatible = []
            for name in names:
                path = project_root / directory / name
                if path in remaining:
                    compatible.append(path)
                    remaining.remove(path)
            if compatible:
                batches.append(tuple(compatible))

    batches.extend((path,) for path in remaining)
    return sorted(batches, key=lambda batch: batch[0])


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


def _prepare_coverage(
    project_root: Path, config_dir: Path, *, include_unexecuted: bool = True,
) -> tuple[Path | None, set[str]]:
    # Keep user-supplied coverage and pytest configuration on the original path.
    config_names = ("test/.coveragerc", ".coveragerc", ".coveragerc.toml", "setup.cfg", "tox.ini", "pyproject.toml")
    config_variables = ("COVERAGE_RCFILE", "COVERAGE_PROCESS_START", "COVERAGE_FORCE_CONFIG", "PYTEST_ADDOPTS")
    if any((project_root / name).is_file() for name in config_names) or any(
        os.environ.get(name) for name in config_variables
    ):
        return None, set()

    import coverage

    sources = tuple((project_root / name).resolve() for name in ("backend", "sdk"))
    omit_dirs = {source / ".venv" for source in sources}
    for scheme in sysconfig.get_scheme_names():
        paths = sysconfig.get_paths(scheme)
        for name in ("purelib", "platlib", "scripts"):
            path = Path(paths[name]).resolve()
            if any(source in path.parents for source in sources):
                omit_dirs.add(path)
    if any(any(char in str(path) for char in "*?[]$,\n\r") for path in (*sources, *omit_dirs)):
        return None, set()

    unexecuted_files = set()
    if include_unexecuted:
        # Only the final report needs the source census to include zero-hit files.
        census = coverage.Coverage(data_file=None, config_file=False, source=list(map(str, sources)), branch=True)
        census.set_option("run:disable_warnings", ["no-data-collected"])
        with census.collect():
            pass
        unexecuted_files = census.get_data().measured_files()
        if not unexecuted_files:
            return None, set()

    config_path = config_dir / "coverage.ini"
    includes = "".join(f"    {path.as_posix()}/*\n" for path in sources)
    omits = "".join(f"    {path.as_posix()}/*\n" for path in sorted(omit_dirs))
    config_path.write_text(f"[run]\ninclude =\n{includes}omit =\n{omits}", encoding="utf-8")
    return config_path, unexecuted_files


def _run_test_batch(
    *,
    index: int,
    test_files: tuple[Path, ...],
    project_root: Path,
    backend_source: Path,
    sdk_source: Path,
    coverage_dir: Path,
    timeout_seconds: int,
    coverage_config: Path | None = None,
) -> dict:
    rel_paths = [path.relative_to(project_root).as_posix() for path in test_files]
    coverage_file = coverage_dir / f".coverage.{index}"
    cov_config = project_root / "test" / ".coveragerc"
    cmd = [
        sys.executable,
        "-m",
        "pytest",
        *rel_paths,
        "-q",
        "--disable-plugin-autoload",
        "--cov-report=",
        "--cov-branch",
        "--disable-warnings",
    ]
    for plugin in _PYTEST_PLUGINS:
        cmd.extend(("-p", plugin))
    if len(test_files) > 1:
        cmd.extend(("-p", "test.ut_batch_plugin", "--continue-on-collection-errors"))
    if coverage_config is None:
        cmd.extend((f"--cov={backend_source}", f"--cov={sdk_source}"))
        if cov_config.exists():
            cmd.append("--cov-config=test/.coveragerc")
    else:
        cmd.extend(("--cov", f"--cov-config={coverage_config}"))

    env = os.environ.copy()
    path_separator = ";" if sys.platform == "win32" else ":"
    env["PYTHONPATH"] = f"{project_root}{path_separator}{env.get('PYTHONPATH', '')}"
    env["COVERAGE_FILE"] = str(coverage_file)
    if cov_config.exists():
        env["COVERAGE_PROCESS_START"] = str(cov_config)

    started = perf_counter()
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
            "file": ", ".join(rel_paths),
            "files": rel_paths,
            "seconds": perf_counter() - started,
            "returncode": 124,
            "stdout": stdout,
            "stderr": stderr + f"\nTimed out after {timeout_seconds} seconds\n",
        }
    return {
        "file": ", ".join(rel_paths),
        "files": rel_paths,
        "seconds": perf_counter() - started,
        "returncode": result.returncode,
        "stdout": result.stdout,
        "stderr": result.stderr,
    }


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
    logger.info(
        "%-60s %s | %s | process %.2fs", result["file"], status, summary, result["seconds"],
    )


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
    logger.info("Total failed pytest processes: %s", len(failed_results))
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


def _report_coverage(current_dir: Path, unexecuted_files: set[str] | None = None) -> bool:
    coverage_data_file = current_dir / ".coverage"
    cov_config = current_dir / ".coveragerc"
    try:
        import coverage

        cov = coverage.Coverage(
            data_file=str(coverage_data_file),
            config_file=str(cov_config) if cov_config.exists() else True,
        )
        cov.load()
        if unexecuted_files:
            data = cov.get_data()
            if not data.has_arcs() and not data.measured_files():
                data.add_arcs({})
            data.touch_files(unexecuted_files - data.measured_files())
            cov.save()
        xml_file = current_dir / "coverage.xml"
        total_coverage = cov.xml_report(outfile=str(xml_file))
        logger.info("\nTotal Coverage: %.1f%%", total_coverage)
        logger.info("XML coverage report generated: %s", xml_file)
    except Exception as exc:
        logger.error("Coverage report failed: %s", exc)
        return False
    return True


def _write_module_results(output: Path, current_dir: Path, project_root: Path, results: list[dict]) -> None:
    import coverage

    output.mkdir(parents=True, exist_ok=True)
    source = coverage.CoverageData(basename=str(current_dir / ".coverage"))
    source.read()
    portable = coverage.CoverageData(basename=str(output / "coverage.data"))
    portable.erase()
    portable.update(source, map_path=lambda name: (project_root / name).relative_to(project_root).as_posix())
    portable.write()
    counts = {key: 0 for key in ("total", "passed", "failed", "skipped")}
    files = []
    for result in results:
        files.extend(result["files"])
        for key, value in _parse_test_counts(result).items():
            counts[key] += value
    receipt = {
        "files": sorted(files), "processes": len(results), "counts": counts,
        "coverage_version": coverage.__version__,
        "sources": sorted(portable.measured_files()),
    }
    (output / "receipt.json").write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")


def _validate_module_results(
    artifacts: Path, project_root: Path, modules: dict[str, list[Path]],
) -> tuple[list[Path], str]:
    receipts = _module_receipts(artifacts, modules)
    counts = {key: 0 for key in ("total", "passed", "failed", "skipped")}
    processes = 0
    data_files = []
    for module, receipt in receipts.items():
        expected = [path.relative_to(project_root).as_posix() for path in modules[module]]
        if receipt["files"] != expected or receipt["counts"]["failed"]:
            raise ValueError(f"UT module {module} did not report its complete, unique and passing file inventory")
        processes += receipt["processes"]
        for key in counts:
            counts[key] += receipt["counts"][key]
        data = artifacts / f"ut-module-{module}" / "coverage.data"
        if not data.is_file():
            raise ValueError(f"Missing coverage data for UT module {module}")
        data_files.append(data)

    logger.info("Verified %s test files across %s pytest processes", sum(map(len, modules.values())), processes)
    logger.info(
        "Total Tests: %(total)s | Passed: %(passed)s | Failed: %(failed)s | Skipped: %(skipped)s", counts,
    )
    return data_files, _common_coverage_version(receipts)


def _merge_modules(
    artifacts: Path, current_dir: Path, project_root: Path, *,
    selected: list[str] | None = None, baseline: Path | None = None, snapshot_output: Path | None = None,
    pr_diff: bool = False,
) -> bool:
    import coverage

    os.chdir(project_root)
    modules = _module_test_files(project_root)
    current = modules if selected is None else {name: modules[name] for name in selected}
    data_files, version = _validate_module_results(artifacts, project_root, current)
    if version != coverage.__version__:
        logger.error("Aggregate coverage version does not match module jobs")
        return False

    merged = coverage.CoverageData(basename=str(current_dir / ".coverage"))
    merged.erase()
    changed = set(_pr_changes(project_root)) if pr_diff or baseline is not None else set()
    if baseline is not None:
        _module_receipts(baseline, modules)
        data_files += [baseline / f"ut-module-{name}" / "coverage.data" for name in modules if name not in current]

    for data in data_files:
        if not data.is_file():
            raise ValueError(f"Missing baseline coverage data: {data.parent.name}")
        source = coverage.CoverageData(basename=str(data))
        source.read()
        if baseline is not None and data.is_relative_to(baseline) and changed.intersection(source.measured_files()):
            raise ValueError(f"Baseline coverage for {data.parent.name} includes changed source files")
        merged.update(source, map_path=lambda name: str(project_root / name))
    merged.write()

    if snapshot_output is not None:
        receipts = _module_receipts(artifacts, modules)
        sources = {module: receipt["sources"] for module, receipt in receipts.items()}
        snapshot_output.write_text(json.dumps(sources) + "\n", encoding="utf-8")

    with TemporaryDirectory(prefix="nexent-ut-coverage-") as config_dir:
        _, unexecuted_files = _prepare_coverage(project_root, Path(config_dir))
        for name in changed:
            path = project_root / name
            if path.suffix == ".py" and path.is_file() and Path(name).parts[0] in {"backend", "sdk"}:
                unexecuted_files.add(str(path))
        return _report_coverage(current_dir, unexecuted_files)


def run_tests(module: str | None = None, module_output: Path | None = None) -> bool:
    current_dir = Path(__file__).resolve().parent
    project_root = current_dir.parent
    backend_source = project_root / "backend"
    sdk_source = project_root / "sdk"

    started = perf_counter()
    os.chdir(project_root)
    check_required_packages()

    if module is None:
        test_files = _collect_test_files(project_root)
    else:
        modules = _module_test_files(project_root)
        if module not in modules:
            raise ValueError(f"Unknown UT module: {module}")
        test_files = modules[module]
        logger.info("Running UT module %s", module)
    if not test_files:
        logger.error("No test files found")
        return False

    for coverage_artifact in [current_dir / ".coverage", *current_dir.glob(".coverage.*")]:
        if coverage_artifact.exists():
            coverage_artifact.unlink()
    coverage_xml = current_dir / "coverage.xml"
    if coverage_xml.exists():
        coverage_xml.unlink()

    batches = _test_batches(project_root, test_files)
    workers = _worker_count(len(batches))
    timeout_seconds = _file_timeout_seconds()
    logger.info("Found %s test files", len(test_files))
    logger.info("Running %s pytest processes with %s worker(s)", len(batches), workers)
    if timeout_seconds:
        logger.info("Timeout per pytest process: %s seconds", timeout_seconds)

    results: list[dict] = []
    with TemporaryDirectory(prefix="nexent-ut-coverage-") as config_dir, ThreadPoolExecutor(max_workers=workers) as executor:
        coverage_config, unexecuted_files = _prepare_coverage(
            project_root, Path(config_dir), include_unexecuted=module is None,
        )
        futures = [
            executor.submit(
                _run_test_batch,
                index=index,
                test_files=batch,
                project_root=project_root,
                backend_source=backend_source,
                sdk_source=sdk_source,
                coverage_dir=current_dir,
                timeout_seconds=timeout_seconds,
                coverage_config=coverage_config,
            )
            for index, batch in enumerate(batches)
        ]
        for future in as_completed(futures):
            result = future.result()
            results.append(result)
            _print_file_result(result)

    logger.info("Sum of pytest process durations: %.2fs", sum(result["seconds"] for result in results))
    _print_test_summary(results)
    failed = [result for result in results if result["returncode"] != 0]
    if failed:
        logger.error("\nFailed pytest processes: %s", len(failed))
        for result in failed[:10]:
            logger.error("\n%s\n%s\n%s", result["file"], result["stdout"][-4000:], result["stderr"][-2000:])
        generate_error_report(results)

    coverage_ok = _combine_coverage(current_dir, project_root)
    if coverage_ok and not failed and module_output is not None:
        _write_module_results(module_output, current_dir, project_root, results)
    elif coverage_ok and module_output is None:
        coverage_ok = _report_coverage(current_dir, unexecuted_files)
    logger.info("UT and coverage elapsed: %.2fs", perf_counter() - started)
    return not failed and coverage_ok


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Run the Nexent Python unit test suite.")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--module")
    mode.add_argument("--list-modules", action="store_true")
    mode.add_argument("--plan-ci", action="store_true")
    parser.add_argument("--pr-diff", action="store_true")
    parser.add_argument("--single-job", action="store_true")
    parser.add_argument("--selected-modules", type=json.loads)
    parser.add_argument("--baseline-index", type=Path)
    parser.add_argument("--baseline-artifacts", type=Path)
    parser.add_argument("--write-baseline-index", type=Path)
    mode.add_argument("--merge-modules", type=Path)
    mode.add_argument("--coverage-version", type=Path, metavar="ARTIFACTS")
    parser.add_argument("--module-output", type=Path)
    args = parser.parse_args()
    if (args.module is None) != (args.module_output is None):
        parser.error("--module and --module-output must be provided together")
    if args.single_job and not args.plan_ci:
        parser.error("--single-job requires --plan-ci")
    if args.pr_diff and not (args.plan_ci or args.merge_modules):
        parser.error("--pr-diff requires --plan-ci or --merge-modules")
    if (args.baseline_artifacts is None) != (args.selected_modules is None):
        parser.error("--baseline-artifacts and --selected-modules must be provided together")
    if args.selected_modules is not None and not (args.merge_modules or args.coverage_version):
        parser.error("--selected-modules requires a coverage merge or version check")
    test_dir = Path(__file__).resolve().parent
    project_root = test_dir.parent
    try:
        if args.plan_ci:
            plan = _ci_plan(project_root, pr_diff=args.pr_diff, single_job=args.single_job, baseline=args.baseline_index)
            print(f"mode={plan['mode']}")
            print(f"modules={json.dumps(plan['modules'])}")
            print(f"artifact_name={plan['artifact_name']}")
            sys.exit(0)
        if args.list_modules:
            modules = _module_test_files(project_root)
            print(json.dumps(sorted(modules, key=lambda module: -len(modules[module]))))
            sys.exit(0)
        if args.coverage_version is not None:
            modules = _module_test_files(project_root)
            selected = {name: modules[name] for name in args.selected_modules} if args.selected_modules else modules
            receipts = _module_receipts(args.coverage_version, selected)
            print(_common_coverage_version(receipts))
            sys.exit(0)
        if args.merge_modules is not None:
            success = _merge_modules(
                args.merge_modules.resolve(), test_dir, project_root, selected=args.selected_modules,
                baseline=args.baseline_artifacts, snapshot_output=args.write_baseline_index, pr_diff=args.pr_diff,
            )
        else:
            success = run_tests(args.module, args.module_output.resolve() if args.module_output else None)
    except (OSError, ValueError, KeyError) as exc:
        logger.error("%s", exc)
        sys.exit(1)
    sys.exit(0 if success else 1)
