# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import json
import runpy
import shutil
from pathlib import Path
from xml.etree import ElementTree

import coverage
import pytest

from test import run_all_test, ut_baseline, ut_coverage_gate


def test_late_baseline_waits_for_exact_successful_push(tmp_path, mocker):
    pending = {"headSha": "base", "event": "push", "status": "in_progress", "databaseId": 7}
    completed = {**pending, "status": "completed", "conclusion": "success"}
    unrelated = [{**completed, "headSha": "other"}, {**completed, "event": "pull_request"}]
    lookup = mocker.patch.object(ut_baseline, "_baseline_runs", side_effect=[
        [*unrelated, pending], [*unrelated, completed],
    ])
    pause = mocker.patch.object(ut_baseline.time, "sleep")
    download = mocker.patch.object(ut_baseline.subprocess, "run")

    def publish_report(*args, **kwargs):
        (tmp_path / "coverage.xml").write_text("<coverage/>")
        return mocker.Mock(returncode=0)

    download.side_effect = publish_report

    ut_baseline.fetch_late_baseline("base", tmp_path)

    assert lookup.call_args_list == [mocker.call("base"), mocker.call("base")]
    pause.assert_called_once()
    download.assert_called_once()
    assert download.call_args.args[0][:4] == ["gh", "run", "download", "7"]
    assert "ut-shard-coverage" in download.call_args.args[0]


def test_missing_baseline_leaves_legacy_fallback_available(tmp_path, mocker):
    mocker.patch.object(ut_baseline, "_baseline_runs", return_value=[])
    pause = mocker.patch.object(ut_baseline.time, "sleep")
    ut_baseline.fetch_late_baseline("base", tmp_path)
    pause.assert_not_called()
    assert not (tmp_path / "coverage.xml").exists()


def test_pending_baseline_fails_explicitly_at_deadline(tmp_path, mocker):
    mocker.patch.object(ut_baseline, "_baseline_runs", return_value=[
        {"headSha": "base", "event": "push", "status": "queued"},
    ])
    mocker.patch.object(ut_baseline.time, "monotonic", side_effect=[100, 400])
    with pytest.raises(TimeoutError, match="base"):
        ut_baseline.fetch_late_baseline("base", tmp_path)


@pytest.fixture
def miniature_project(tmp_path, monkeypatch):
    files = {
        "backend/decision.py": (
            "def choose(enabled, fallback):\n"
            "    if enabled:\n"
            "        return 'enabled'\n"
            "    if fallback:\n"
            "        return 'fallback'\n"
            "    return 'disabled'\n"
        ),
        "backend/unused.py": "VALUE = 42\n",
        "backend/.venv/pyvenv.cfg": "include-system-site-packages = false\n",
        "backend/.venv/lib/python3.11/site-packages/dependency/__init__.py": "VALUE = 1\n",
        "sdk/package/__init__.py": "",
        "sdk/package/unused.py": "VALUE = 42\n",
        "sdk/nonpackage/not_discovered.py": "VALUE = 42\n",
    }
    for branch, args in (("enabled", "True, False"), ("disabled", "False, False")):
        files[f"test/backend/test_{branch}.py"] = (
            "import os\n"
            "import runpy\n"
            "from pathlib import Path\n"
            "def test_decision():\n"
            "    assert os.environ.get('COVERAGE_PROCESS_START') == os.environ.get('UT_EXPECTED_COVERAGE_START')\n"
            "    root = Path(__file__).resolve().parents[2]\n"
            "    namespace = runpy.run_path(str(root / 'backend' / 'decision.py'))\n"
            f"    assert namespace['choose']({args}) == {branch!r}\n"
        )
    for path, source in files.items():
        destination = tmp_path / path
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(source, encoding="utf-8")
    plugin = Path(run_all_test.__file__).with_name("ut_batch_plugin.py")
    (tmp_path / "test" / "__init__.py").touch()
    (tmp_path / "test" / plugin.name).write_bytes(plugin.read_bytes())
    monkeypatch.chdir(tmp_path)
    for variable in (
        "COVERAGE_RCFILE", "COVERAGE_PROCESS_START", "PYTEST_ADDOPTS",
        "UT_EXPECTED_COVERAGE_START", "NEXENT_PYTEST_TARGETS",
    ):
        monkeypatch.delenv(variable, raising=False)
    return tmp_path


def _run_miniature_suite(project, output, *, config=None, unexecuted_files=None, batch=False):
    output.mkdir(exist_ok=True)
    paths = sorted((project / "test" / "backend").glob("test_*.py"))
    batches = [tuple(paths)] if batch else [(path,) for path in paths]
    for index, paths in enumerate(batches):
        result = run_all_test._run_test_batch(
            index=index, test_files=paths, project_root=project, backend_source=project / "backend",
            sdk_source=project / "sdk", coverage_dir=output, timeout_seconds=15, coverage_config=config,
        )
        assert result["returncode"] == 0, result["stdout"] + result["stderr"]

    assert run_all_test._combine_coverage(output, project)
    assert run_all_test._report_coverage(output, unexecuted_files=unexecuted_files)

    data = coverage.CoverageData(basename=str(output / ".coverage"))
    data.read()
    assert data.has_arcs()
    report = ElementTree.parse(output / "coverage.xml").getroot()
    report.attrib.pop("timestamp", None)
    return data, report


def test_coverage_census_preserves_legacy_branches_and_zero_hit_files(miniature_project):
    project = miniature_project
    prepared = project / "prepared"
    prepared.mkdir()
    config, unexecuted_files = run_all_test._prepare_coverage(project, prepared)

    assert config is not None
    assert str(project / "backend" / "unused.py") in unexecuted_files
    assert str(project / "sdk" / "package" / "unused.py") in unexecuted_files
    assert not any(".venv" in path or "nonpackage" in path for path in unexecuted_files)

    baseline_data, baseline_report = _run_miniature_suite(project, project / "baseline")
    prepared_data, prepared_report = _run_miniature_suite(
        project, prepared, config=config, unexecuted_files=unexecuted_files, batch=True,
    )

    measured_branch = str(project / "backend" / "decision.py")
    assert set(prepared_data.arcs(measured_branch)) == set(baseline_data.arcs(measured_branch))
    assert {(2, 3), (2, 4), (4, 6)} <= set(prepared_data.arcs(measured_branch))
    assert ElementTree.tostring(prepared_report) == ElementTree.tostring(baseline_report)
    hit_rates = {node.get("filename"): node.get("line-rate") for node in prepared_report.iter("class")}
    assert hit_rates["backend/unused.py"] == "0"
    assert hit_rates["sdk/package/unused.py"] == "0"


def test_coverage_census_defers_to_project_config(monkeypatch, miniature_project):
    project = miniature_project
    custom_config = project / "test" / ".coveragerc"
    custom_config.write_text("[run]\nomit = */backend/unused.py\n", encoding="utf-8")
    monkeypatch.setenv("UT_EXPECTED_COVERAGE_START", str(custom_config))

    prepared = project / "prepared"
    prepared.mkdir()
    config, unexecuted_files = run_all_test._prepare_coverage(project, prepared)

    assert config is None
    assert not unexecuted_files
    _, report = _run_miniature_suite(project, project / "test", config=config, unexecuted_files=unexecuted_files)
    filenames = {node.get("filename") for node in report.iter("class")}
    assert "backend/unused.py" not in filenames
    assert "sdk/package/unused.py" in filenames


def test_coverage_census_handles_a_suite_with_no_source_hits(miniature_project):
    project = miniature_project
    for path in (project / "test" / "backend").glob("test_*.py"):
        path.write_text("def test_without_importing_source():\n    assert True\n", encoding="utf-8")

    prepared = project / "prepared"
    prepared.mkdir()
    config, unexecuted_files = run_all_test._prepare_coverage(project, prepared)
    assert config is not None
    _, report = _run_miniature_suite(project, prepared, config=config, unexecuted_files=unexecuted_files)

    assert report.get("lines-covered") == "0"
    assert int(report.get("lines-valid")) > 0
    assert report.get("branches-covered") == "0"
    assert int(report.get("branches-valid")) > 0



def test_batch_preserves_no_tests_collected_failure(miniature_project):
    directory = miniature_project / "test" / "backend"
    empty = directory / "test_empty.py"
    empty.touch()
    populated = directory / "test_enabled.py"

    result = run_all_test._run_test_batch(
        index=0, test_files=(empty, populated), project_root=miniature_project,
        backend_source=miniature_project / "backend", sdk_source=miniature_project / "sdk",
        coverage_dir=miniature_project, timeout_seconds=15,
    )

    assert result["returncode"] == pytest.ExitCode.NO_TESTS_COLLECTED
    assert "No tests collected from: test/backend/test_empty.py" in result["stdout"]
    assert "1 passed" in result["stdout"]


def test_module_results_accept_relative_coverage_paths(miniature_project):
    project = miniature_project
    test_dir = project / "test"
    config = test_dir / ".coveragerc"
    config.write_text("[run]\nrelative_files = true\nbranch = true\nsource = backend\n", encoding="utf-8")
    measured = coverage.Coverage(data_file=str(test_dir / ".coverage"), config_file=str(config))
    with measured.collect():
        runpy.run_path(str(project / "backend" / "decision.py"))["choose"](True, False)
    measured.save()
    expected = str(Path("backend") / "decision.py")
    assert expected in measured.get_data().measured_files()

    output = project / "artifacts" / "ut-module-enabled"
    files = ["test/backend/test_enabled.py"]
    result = {"files": files, "stdout": "1 passed in 0.01s", "returncode": 0}
    run_all_test._write_module_results(output, test_dir, project, [result])

    data = coverage.CoverageData(basename=str(output / "coverage.data"))
    data.read()
    assert data.measured_files() == measured.get_data().measured_files()
    assert data.arcs(expected) == measured.get_data().arcs(expected)
    receipt = json.loads((output / "receipt.json").read_text(encoding="utf-8"))
    assert receipt["files"] == files
    assert receipt["counts"]["passed"] == 1


def test_module_merge_preserves_branch_data_and_rejects_incomplete_results(miniature_project):
    project = miniature_project
    test_dir = project / "test"
    artifacts = project / "artifacts"
    backend_tests = test_dir / "backend"
    disabled = (backend_tests / "test_disabled.py").read_text(encoding="utf-8")
    (backend_tests / "test_fallback.py").write_text(
        disabled.replace("False, False", "False, True").replace("'disabled'", "'fallback'"),
        encoding="utf-8",
    )
    baseline_data, baseline_xml = _run_miniature_suite(project, project / "baseline")
    artifacts.mkdir()
    config, unexecuted = run_all_test._prepare_coverage(project, artifacts, include_unexecuted=False)
    assert config is not None and not unexecuted
    paths = sorted((test_dir / "backend").glob("test_*.py"))
    modules = {path.stem.removeprefix("test_"): [path.relative_to(project).as_posix()] for path in paths}
    (test_dir / "ut_modules.json").write_text(json.dumps({"modules": modules, "source_paths": {}}), encoding="utf-8")
    for index, (module, targets) in enumerate(modules.items()):
        path = project / targets[0]
        result = run_all_test._run_test_batch(
            index=index, test_files=(path,), project_root=project,
            backend_source=project / "backend", sdk_source=project / "sdk",
            coverage_dir=test_dir, timeout_seconds=15, coverage_config=config,
        )
        assert result["returncode"] == 0, result["stdout"] + result["stderr"]
        assert run_all_test._combine_coverage(test_dir, project)
        output = artifacts / f"ut-module-{module}"
        run_all_test._write_module_results(output, test_dir, project, [result])
        portable = coverage.CoverageData(basename=str(output / "coverage.data"))
        portable.read()
        assert str(Path("backend") / "decision.py") in portable.measured_files()

    planned_modules = run_all_test._module_test_files(project)
    selected = {"enabled": planned_modules["enabled"]}
    selected_artifacts = project / "selected-artifacts"
    copied = shutil.copytree(artifacts / "ut-module-enabled", selected_artifacts / "ut-module-enabled")
    assert run_all_test._validate_module_results(selected_artifacts, project, selected) == (
        [copied / "coverage.data"], coverage.__version__,
    )
    with pytest.raises(ValueError, match="extra.*ut-module-disabled"):
        run_all_test._validate_module_results(artifacts, project, selected)

    receipts = run_all_test._module_receipts(artifacts, planned_modules)
    assert run_all_test._common_coverage_version(receipts) == coverage.__version__
    assert run_all_test._merge_modules(artifacts, test_dir, project)
    merged = coverage.CoverageData(basename=str(test_dir / ".coverage"))
    merged.read()
    assert merged.measured_files() == baseline_data.measured_files()
    assert all(merged.arcs(path) == baseline_data.arcs(path) for path in merged.measured_files())
    merged_xml = ElementTree.parse(test_dir / "coverage.xml").getroot()
    merged_xml.attrib.pop("timestamp", None)
    assert ElementTree.tostring(merged_xml) == ElementTree.tostring(baseline_xml)

    disabled = artifacts / "ut-module-disabled"
    missing = project / disabled.name
    disabled.rename(missing)
    with pytest.raises(ValueError, match="missing.*ut-module-disabled"):
        run_all_test._merge_modules(artifacts, test_dir, project)
    missing.rename(disabled)

    receipt = artifacts / "ut-module-enabled" / "receipt.json"
    recorded = json.loads(receipt.read_text(encoding="utf-8"))
    recorded["files"] = [paths[0].relative_to(project).as_posix()]
    receipt.write_text(json.dumps(recorded), encoding="utf-8")
    with pytest.raises(ValueError, match="did not report its complete.*file inventory"):
        run_all_test._merge_modules(artifacts, test_dir, project)

@pytest.mark.parametrize(
    ("patch_hits", "old_module_hits", "passes"),
    [(9, 9, True), (8, 8, False), (9, 10, False)],
    ids=["exact-threshold-and-no-drop", "patch-below-threshold", "affected-module-drop"],
)
def test_pr_coverage_gate_uses_patch_threshold_and_exact_module_baseline(
    tmp_path, monkeypatch, mocker, patch_hits, old_module_hits, passes,
):
    source = tmp_path / "backend" / "ops" / "example.py"
    source.parent.mkdir(parents=True)
    source.touch()
    monkeypatch.chdir(tmp_path)
    mocker.patch.object(ut_coverage_gate, "_git", side_effect=[
        b"backend/ops/example.py\0", b"@@ -0,0 +1,10 @@\n",
    ])
    report = tmp_path / "coverage.xml"
    root = ElementTree.Element("coverage")
    class_node = ElementTree.SubElement(root, "class", filename="backend/ops/example.py")
    lines = ElementTree.SubElement(class_node, "lines")
    for number in range(1, 11):
        ElementTree.SubElement(lines, "line", number=str(number), hits=str(int(number <= patch_hits)))
    # A loss in an untouched module does not affect this production-only PR.
    external = ElementTree.SubElement(root, "class", filename="backend/gateway/identity.py")
    ElementTree.SubElement(ElementTree.SubElement(external, "lines"), "line", number="1", hits="0")
    ElementTree.ElementTree(root).write(report)
    baseline = tmp_path / "baseline.json"
    baseline.write_text(json.dumps({
        "commit_file_url": "https://app.codecov.io/example/commit/base/tree/",
        "totals": {"lines": 11},
        "files": [
            {"name": "backend/ops/example.py", "totals": {"hits": old_module_hits, "lines": 10}},
            {"name": "backend/gateway/identity.py", "totals": {"hits": 1, "lines": 1}},
        ],
    }))
    assert ut_coverage_gate.check_coverage(report, baseline, "base") is passes
