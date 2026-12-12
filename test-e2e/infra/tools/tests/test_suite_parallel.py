# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Exercise bounded Case scheduling with real owned subprocesses and offline receipts."""

import json
import os
from pathlib import Path
import signal
import sys
import time

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import suite
import suite_runtime
from validation_policy import report


def python_command(directory, name, body, timeout=10):
    return [sys.executable, "-c", body], directory / f"{name}.log", timeout


def test_four_cases_overlap_and_exit_codes_are_independent(tmp_path):
    commands = {}
    names = ("a", "b", "c", "d")
    for name, code in zip(names, (0, 7, 0, 0)):
        body = ("from pathlib import Path\nimport time\n"
                f"Path({name!r}).touch()\n"
                f"while not all(Path(peer).exists() for peer in {names!r}):\n    time.sleep(0.02)\n"
                f"raise SystemExit({code})\n")
        commands[name] = python_command(tmp_path, name, body)
    finished, interrupted = suite_runtime.logged_parallel(commands, tmp_path, os.environ)
    assert not interrupted
    assert {name: result[0] for name, result in finished.items()} == {"a": 0, "b": 7, "c": 0, "d": 0}


def test_parallel_timeout_does_not_end_its_sibling(tmp_path, monkeypatch):
    spawned = []
    start = suite_runtime.start_logged_process

    def observe(*args, **kwargs):
        process = start(*args, **kwargs)
        spawned.append(process)
        return process

    monkeypatch.setattr(suite_runtime, "start_logged_process", observe)
    finished, interrupted = suite_runtime.logged_parallel({
        "slow": python_command(tmp_path, "slow", "import time; time.sleep(30)", timeout=0.4),
        "healthy": python_command(tmp_path, "healthy", "import time; time.sleep(0.6)"),
    }, tmp_path, os.environ)
    assert not interrupted
    assert {name: result[0] for name, result in finished.items()} == {"slow": 124, "healthy": 0}
    assert all(process.poll() is not None for process in spawned)


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Checks descendant state through procfs")
def test_parallel_timeout_reclaims_descendants(tmp_path):
    body = ("from pathlib import Path\nimport subprocess, sys, time\n"
            "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)'])\n"
            "Path('child.pid').write_text(str(child.pid), encoding='ascii')\n"
            "time.sleep(30)\n")
    finished, _ = suite_runtime.logged_parallel({
        "tree": python_command(tmp_path, "tree", body, timeout=1),
        "peer": python_command(tmp_path, "peer", "pass"),
    }, tmp_path, os.environ)
    assert finished["tree"][0] == 124
    pid = (tmp_path / "child.pid").read_text(encoding="ascii")
    state = Path(f"/proc/{pid}/stat")
    for _ in range(20):
        try:
            if state.read_text(encoding="utf-8").split(") ", 1)[1][0] == "Z":
                break
        except FileNotFoundError:
            break
        time.sleep(0.05)
    else:
        pytest.fail("Timed-out Case left an active descendant")


def test_parallel_signal_retains_completed_result_and_joins_active_worker(tmp_path, monkeypatch):
    spawned = []
    start = suite_runtime.start_logged_process

    def interrupt_after_launch(*args, **kwargs):
        process = start(*args, **kwargs)
        spawned.append(process)
        if len(spawned) == 1:
            process.wait(timeout=5)
        else:
            signal.raise_signal(signal.SIGTERM)
        return process

    monkeypatch.setattr(suite_runtime, "start_logged_process", interrupt_after_launch)
    original_handler = signal.getsignal(signal.SIGTERM)
    finished, interrupted = suite_runtime.logged_parallel({
        "done": python_command(tmp_path, "done", "pass"),
        "still-running": python_command(tmp_path, "still-running", "import time; time.sleep(30)"),
    }, tmp_path, os.environ)
    assert interrupted
    assert {name: result[0] for name, result in finished.items()} == {"done": 0}
    assert all(process.poll() is not None for process in spawned)
    assert signal.getsignal(signal.SIGTERM) == original_handler


def write_serial_binding(repo, value):
    case_id = "RUNNER-SERIAL-D1-001"
    directory = repo / "test-e2e/cases" / case_id
    directory.mkdir(parents=True)
    (directory / "case.yaml").write_text(
        "schema_version: '1.0'\nstage: D1\nmodule: runner\n"
        f"case:\n  case_id: {case_id}\n  status: active\n  automation: automated\n",
        encoding="utf-8",
    )
    (directory / "test.py").write_text("def test_example():\n    pass\n", encoding="utf-8")
    (directory / "execution.yaml").write_text(
        f"schema_version: '1.0'\ncase_id: {case_id}\nrun_serial: {value}\n"
        "implementations:\n- framework: pytest\n  file: test.py\n  selector: test_example\n",
        encoding="utf-8",
    )
    return case_id


def test_dispatch_preserves_serial_barriers_and_keeps_order(tmp_path):
    serial_id = write_serial_binding(tmp_path, "true")
    issues, registry = suite.inspect(tmp_path, case_ids={serial_id})
    assert not issues
    [serial_case] = registry["cases"]
    assert serial_case["execution"]["run_serial"] is True
    groups = [("a", "b", "c", "d"), ("e", "f", "g", "h")]
    parallel_cases = [
        [{"case_id": name, "stage": "D1", "status": "active",
          "execution": {"implementations": [{"framework": "vitest"}]}} for name in names]
        for names in groups
    ]
    records = [*parallel_cases[0], serial_case, *parallel_cases[1]]
    events = []

    def run_wave(wave):
        ids = [record["case_id"] for record in wave]
        events.append(("wave", tuple(ids)))
        return dict.fromkeys(reversed(ids), (0, "start", 0.1)), False

    def run(workers):
        for record, result in suite.dispatch_stage(
            records, workers=workers, eligible=suite.can_parallelize_d1,
            check_source=lambda: None, run_wave=run_wave,
        ):
            events.append(("receipt" if result else "serial", record["case_id"]))

    run(4)
    assert events == [
        ("wave", groups[0]), *(("receipt", case_id) for case_id in groups[0]),
        ("serial", serial_id),
        ("wave", groups[1]), *(("receipt", case_id) for case_id in groups[1]),
    ]
    events.clear()
    run(1)
    assert events == [("serial", record["case_id"]) for record in records]


@pytest.mark.parametrize("value", ['"true"', "null", "1"])
def test_execution_rejects_non_boolean_run_serial(tmp_path, value):
    case_id = write_serial_binding(tmp_path, value)
    issues, _ = suite.inspect(tmp_path, case_ids={case_id})
    assert any(issue.code == "CASE_EXECUTION_INVALID" and issue.location == "run_serial" for issue in issues)


def test_parallel_interruption_reports_finished_sibling_without_dispatching_more():
    records = [{"case_id": name} for name in ("stopped", "finished", "later")]
    dispatched = suite.dispatch_stage(
        records, workers=2, eligible=lambda _: True, check_source=lambda: None,
        run_wave=lambda _: ({"finished": (0, "start", 0.1)}, True),
    )
    assert next(dispatched) == (records[1], (0, "start", 0.1))
    with pytest.raises(KeyboardInterrupt):
        next(dispatched)


def test_pipeline_parallelism_is_optional_and_capped_at_four(tmp_path):
    repo = Path(suite.__file__).resolve().parents[3]
    path = tmp_path / "config/pipeline.yaml"
    path.parent.mkdir()
    default = "schema_version: 1\ncase_timeout_seconds: 5\ncommand_timeout_seconds: 5\nhooks: {}\n"
    path.write_text(default, encoding="utf-8")
    assert suite.config(repo, tmp_path).get("d1_case_workers", 1) == 1
    path.write_text(default + "d1_case_workers: 2\n", encoding="utf-8")
    assert suite.config(repo, tmp_path)["d1_case_workers"] == 2
    path.write_text(default + "d1_case_workers: 4\n", encoding="utf-8")
    assert suite.config(repo, tmp_path)["d1_case_workers"] == 4
    path.write_text(default + "d1_case_workers: 5\n", encoding="utf-8")
    with pytest.raises(ValueError, match="d1_case_workers"):
        suite.config(repo, tmp_path)


@pytest.mark.parametrize("framework", ["pytest", "vitest", "custom"])
def test_offline_d1_frameworks_can_parallelize(framework):
    record = {"stage": "D1", "status": "active",
              "execution": {"implementations": [{"framework": framework}]}}
    assert suite.can_parallelize_d1(record)


@pytest.mark.parametrize("shared_fields", [
    {"required_mock_services": ["shared"]},
    {"required_assets": ["shared"]},
    {"preparation": {"families": ["shared"]}},
    {"implementations": [{"framework": "pytest", "profiles": ["real"]}]},
])
def test_shared_or_live_resources_require_serial_execution(shared_fields):
    record = {"stage": "D1", "status": "active",
              "execution": {"implementations": [{"framework": "pytest"}], **shared_fields}}
    assert not suite.can_parallelize_d1(record)


def test_suite_journals_each_parallel_result_once(tmp_path, monkeypatch):
    records = [
        {"case_id": name, "stage": stage, "status": "active",
         "execution": {"implementations": [{"framework": "pytest", "profiles": ["mock"]}]}}
        for name, stage in [("a", "D1"), ("b", "D1"), ("d2", "D2")]
    ]
    directory = tmp_path / "batch"
    events = []

    def receipt(case_id, stage, result):
        suite_runtime.save(directory / "cases" / case_id / "receipt.json",
                           {"case_id": case_id, "stage": stage, "result": result, "cleanup_exit_code": 0})

    def parallel(commands, *_):
        assert list(commands) == ["a", "b"]
        events.append("wave")
        receipt("b", "D1", "PASS")
        receipt("a", "D1", "FAIL")
        return {"b": (0, "b-start", 0.1), "a": (1, "a-start", 0.2)}, False

    def serial(command, *_):
        assert command[command.index("--case") + 1] == "d2"
        events.append("d2")
        receipt("d2", "D2", "PASS")
        return 0

    monkeypatch.setattr(suite, "fingerprint", lambda _: {"head": "test"})
    monkeypatch.setattr(suite, "machine_environment", lambda *_: {})
    monkeypatch.setattr(suite, "static_requirements", lambda *_args, **_kwargs: set())
    monkeypatch.setattr(suite, "static_inventory", lambda *_args, **_kwargs: [])
    monkeypatch.setattr(suite, "enrich_ownership", lambda _, items, __: (
        [dict(item, git_last_modifier={}, responsibility={}) for item in items], []))
    monkeypatch.setattr(suite, "logged_parallel", parallel)
    monkeypatch.setattr(suite, "logged", serial)

    assert suite._execute(tmp_path, tmp_path, records, {"case_timeout_seconds": 8, "d1_case_workers": 2},
                          directory=directory, validation_report=report(tmp_path, [], records)) == 1
    rows = [json.loads(line) for line in (directory / "results.journal.jsonl").read_text(encoding="utf-8").splitlines()]
    assert [(row["case_id"], row["result"]) for row in rows] == [("a", "FAIL"), ("b", "PASS"), ("d2", "PASS")]
    assert rows[0]["duration_seconds"] == 0.2
    assert events == ["wave", "d2"]
    summary = json.loads((directory / "summary.json").read_text(encoding="utf-8"))
    assert summary["execution_complete"]
