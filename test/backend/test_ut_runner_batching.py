# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import pytest

from test import run_all_test


A2A_TEST = "test/backend/consts/test_a2a_models.py"
AGENT_TEST = "test/backend/consts/test_agent.py"
REPORT = """
<testsuites>
  <testsuite name="pytest" tests="3" errors="0" failures="0" skipped="2">
    <testcase file="backend/consts/test_agent.py" name="test_agent" time="0.050">
      <skipped type="pytest.skip" message="feature unavailable" />
    </testcase>
    <testcase file="test/backend/consts/test_a2a_models.py" name="test_a2a" time="0.125" />
    <testcase file="test/backend/consts/test_a2a_models.py" name="test_a2a_optional" time="0.025">
      <skipped type="pytest.skip" message="optional dependency unavailable" />
    </testcase>
  </testsuite>
</testsuites>
"""


def test_batch_selection_only_groups_exact_allowlisted_paths(tmp_path):
    same_name = tmp_path / "test/sdk/test_a2a_models.py"
    unlisted = tmp_path / "test/backend/consts/test_not_validated.py"
    a2a = tmp_path / A2A_TEST
    agent = tmp_path / AGENT_TEST

    assert run_all_test._test_file_groups([same_name, a2a, unlisted, agent], tmp_path) == [
        [(0, same_name)],
        [(1, a2a), (3, agent)],
        [(2, unlisted)],
    ]


@pytest.mark.parametrize("selected", [[], [A2A_TEST]], ids=["empty", "single-allowlisted"])
def test_batch_selection_preserves_target_subset(tmp_path, selected):
    files = [tmp_path / path for path in selected]

    assert run_all_test._test_file_groups(files, tmp_path) == [
        [(index, path)] for index, path in enumerate(files)
    ]


def test_batch_report_returns_counts_and_summed_case_times_per_file(tmp_path):
    report_path = tmp_path / "junit.xml"
    report_path.write_text(REPORT, encoding="utf-8")

    results = run_all_test._read_batch_results(report_path, [A2A_TEST, AGENT_TEST], "1 passed, 2 skipped in 1.20s")

    assert results is not None
    by_file = {result["file"]: result for result in results}
    assert set(by_file) == {A2A_TEST, AGENT_TEST}
    assert all(result["returncode"] == 0 and result["stderr"] == "" for result in results)
    assert run_all_test._parse_test_counts(by_file[A2A_TEST]) == {
        "total": 2, "passed": 1, "failed": 0, "skipped": 1,
    }
    assert run_all_test._parse_test_counts(by_file[AGENT_TEST]) == {
        "total": 1, "passed": 0, "failed": 0, "skipped": 1,
    }
    assert "in 0.15s (batched case time)" in by_file[A2A_TEST]["stdout"]
    assert "in 0.05s (batched case time)" in by_file[AGENT_TEST]["stdout"]


def test_batch_report_requests_fallback_if_a_requested_file_has_no_cases(tmp_path):
    report_path = tmp_path / "junit.xml"
    report_path.write_text(REPORT.replace("backend/consts/test_agent.py", A2A_TEST), encoding="utf-8")

    assert run_all_test._read_batch_results(
        report_path, [A2A_TEST, AGENT_TEST], "1 passed, 2 skipped in 1.20s",
    ) is None


def test_batch_report_requests_fallback_if_report_is_missing(tmp_path):
    assert run_all_test._read_batch_results(
        tmp_path / "missing.xml", [A2A_TEST, AGENT_TEST], "1 passed, 2 skipped in 1.20s",
    ) is None


@pytest.mark.parametrize(
    ("report", "summary"),
    [
        (REPORT.replace('<skipped type="pytest.skip"', '<skipped type="pytest.xfail"', 1),
         "1 passed, 1 skipped, 1 xfailed in 1.20s"),
        (REPORT, "1 xpassed, 2 skipped in 1.20s"),
    ],
    ids=["xfail", "xpass"],
)
def test_batch_report_requests_fallback_for_expected_failures(tmp_path, report, summary):
    report_path = tmp_path / "junit.xml"
    report_path.write_text(report, encoding="utf-8")

    assert run_all_test._read_batch_results(report_path, [A2A_TEST, AGENT_TEST], summary) is None


@pytest.mark.parametrize(
    ("batch_returncode", "isolated_returncode"),
    [(1, 1), (1, 0), (124, 124)],
    ids=["reproduced-failure", "batch-only-failure", "timeout"],
)
def test_failed_batch_discards_coverage_before_isolated_retries(tmp_path, mocker, batch_returncode, isolated_returncode):
    group = [(2, tmp_path / A2A_TEST), (5, tmp_path / AGENT_TEST)]
    other_coverage = tmp_path / ".coverage.batch.20"
    other_coverage.touch()

    def fail_batch(**kwargs):
        assert kwargs["test_paths"] == [A2A_TEST, AGENT_TEST]
        coverage_file = kwargs["coverage_file"]
        assert coverage_file.name == ".coverage.batch.2"
        assert coverage_file.parent.parent == tmp_path
        assert kwargs["timeout_seconds"] == 30
        coverage_file.touch()
        coverage_file.with_name(f"{coverage_file.name}.child").touch()
        coverage_file.with_name(f"{coverage_file.name}-journal").touch()
        return {"returncode": batch_returncode, "stdout": "", "stderr": "batch failed"}

    def run_in_isolation(**kwargs):
        assert list(tmp_path.iterdir()) == [other_coverage]
        path = kwargs["test_file"].relative_to(tmp_path).as_posix()
        if path == A2A_TEST and isolated_returncode:
            return {"file": path, "returncode": isolated_returncode, "stdout": "", "stderr": "isolated failure"}
        return {"file": path, "returncode": 0, "stdout": "1 passed in 0.10s", "stderr": ""}

    batch = mocker.patch.object(run_all_test, "_run_pytest", side_effect=fail_batch)
    isolated = mocker.patch.object(run_all_test, "_run_test_file", side_effect=run_in_isolation)

    results = run_all_test._run_test_group(
        group, project_root=tmp_path, backend_source=tmp_path / "backend",
        sdk_source=tmp_path / "sdk", coverage_dir=tmp_path, timeout_seconds=30,
    )

    batch.assert_called_once()
    assert [(call.kwargs["index"], call.kwargs["test_file"], call.kwargs["timeout_seconds"])
            for call in isolated.call_args_list] == [(2, group[0][1], 30), (5, group[1][1], 30)]
    assert [result["file"] for result in results] == [A2A_TEST, AGENT_TEST]
    assert [result["returncode"] for result in results] == [isolated_returncode, 0]
    assert other_coverage.is_file()


def test_successful_batch_keeps_coverage_and_uses_report_without_retries(tmp_path, mocker):
    group = [(2, tmp_path / A2A_TEST), (5, tmp_path / AGENT_TEST)]

    def pass_batch(**kwargs):
        coverage_file = kwargs["coverage_file"]
        coverage_file.touch()
        coverage_file.with_name(f"{coverage_file.name}.child").touch()
        kwargs["report_path"].write_text(REPORT, encoding="utf-8")
        return {"returncode": 0, "stdout": "1 passed, 2 skipped in 1.20s", "stderr": ""}

    batch = mocker.patch.object(run_all_test, "_run_pytest", side_effect=pass_batch)
    isolated = mocker.patch.object(run_all_test, "_run_test_file")

    results = run_all_test._run_test_group(
        group, project_root=tmp_path, backend_source=tmp_path / "backend",
        sdk_source=tmp_path / "sdk", coverage_dir=tmp_path, timeout_seconds=30,
    )

    batch.assert_called_once()
    isolated.assert_not_called()
    assert [result["file"] for result in results] == [A2A_TEST, AGENT_TEST]
    assert all(result["returncode"] == 0 and "(batched case time)" in result["stdout"] for result in results)
    assert {path.name for path in tmp_path.iterdir()} == {".coverage.batch.2", ".coverage.batch.2.child"}
