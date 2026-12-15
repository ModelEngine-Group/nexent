# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import json
from pathlib import Path

import pytest

from test import run_all_test


@pytest.mark.parametrize(
    ("cpu_count", "total_files", "expected"),
    [(12, 20, 8), (4, 20, 4), (12, 3, 3), (None, 20, 1), (12, 0, 1)],
    ids=["default-limit", "cpu-limit", "file-limit", "unknown-cpu-count", "no-files"],
)
def test_default_worker_count_respects_cpu_and_file_limits(monkeypatch, mocker, cpu_count, total_files, expected):
    monkeypatch.delenv("NEXENT_PYTEST_WORKERS", raising=False)
    mocker.patch.object(run_all_test.os, "cpu_count", return_value=cpu_count)

    assert run_all_test._worker_count(total_files) == expected


def test_explicit_worker_count_can_exceed_default_and_cpu_count(monkeypatch, mocker):
    monkeypatch.setenv("NEXENT_PYTEST_WORKERS", "12")
    mocker.patch.object(run_all_test.os, "cpu_count", return_value=8)

    assert run_all_test._worker_count(20) == 12
    assert run_all_test._worker_count(3) == 3


def test_runner_starts_one_pytest_process_per_file(tmp_path, mocker):
    run_subprocess = mocker.patch.object(
        run_all_test.subprocess, "run",
        return_value=mocker.Mock(returncode=0, stdout="1 passed in 0.10s", stderr=""),
    )
    paths = ["test/backend/consts/test_a2a_models.py", "test/backend/consts/test_agent.py"]

    for index, path in enumerate(paths):
        result = run_all_test._run_test_batch(
            index=index, test_files=(tmp_path / path,), project_root=tmp_path,
            backend_source=tmp_path / "backend", sdk_source=tmp_path / "sdk",
            coverage_dir=tmp_path, timeout_seconds=30,
        )
        assert result["file"] == path
        assert result["returncode"] == 0

    assert run_subprocess.call_count == len(paths)
    for index, call in enumerate(run_subprocess.call_args_list):
        command = call.args[0]
        assert [arg for arg in command if arg.endswith(".py")] == [paths[index]]
        assert "--disable-plugin-autoload" in command
        assert [plugin for option, plugin in zip(command, command[1:]) if option == "-p"] == [
            "pytest_cov", "asyncio", "anyio", "pytest_mock",
        ]
        assert "--cov-branch" in command
        assert call.kwargs["timeout"] == 30
        assert call.kwargs["env"]["COVERAGE_FILE"] == str(tmp_path / f".coverage.{index}")


def test_batch_mode_shares_only_selected_files_from_the_manifest(tmp_path, monkeypatch):
    manifest = tmp_path / "test" / "ut_batches.json"
    manifest.parent.mkdir()
    manifest.write_text('{"test/backend": [["test_a.py", "test_b.py"], ["test_c.py", "test_d.py"]]}', encoding="utf-8")
    file_a, file_b, file_c, file_d = (tmp_path / "test" / "backend" / f"test_{name}.py" for name in "abcd")
    files = [file_a, file_b, file_d]

    monkeypatch.delenv("NEXENT_PYTEST_BATCHES", raising=False)
    assert run_all_test._test_batches(tmp_path, files) == [(file_a,), (file_b,), (file_d,)]
    monkeypatch.setenv("NEXENT_PYTEST_BATCHES", "1")
    assert run_all_test._test_batches(tmp_path, files) == [(file_a, file_b), (file_d,)]
    assert run_all_test._test_batches(tmp_path, [file_a, file_c, file_d]) == [(file_a,), (file_c, file_d)]


def test_checked_in_batches_have_unique_files_in_one_module():
    root = Path(run_all_test.__file__).resolve().parents[1]
    manifest = json.loads((root / "test" / "ut_batches.json").read_text(encoding="utf-8"))
    owners = {path: module for module, files in run_all_test._module_test_files(root).items() for path in files}
    assigned = set()

    for directory, groups in manifest.items():
        for names in groups:
            assert 2 <= len(names) <= 8, (directory, names)
            for name in names:
                path = root / directory / name
                assert path in owners, path
                assert path not in assigned, path
                assigned.add(path)
            assert len({owners[root / directory / name] for name in names}) == 1, (directory, names)

def test_new_ut_follows_the_registered_module_and_unowned_file_fails(tmp_path, monkeypatch):
    backend = tmp_path / "test" / "backend"
    gateway = backend / "gateway" / "identity"
    gateway.mkdir(parents=True)
    existing = gateway / "test_identity.py"
    existing.touch()
    registry = backend.parent / "ut_modules.json"
    registry.write_text('{"gateway": ["test/backend/gateway"]}', encoding="utf-8")
    monkeypatch.setenv("NEXENT_PYTEST_TARGETS", str(existing))

    new = gateway / "test_session.py"
    new.touch()
    assert run_all_test._module_test_files(tmp_path) == {"gateway": [existing, new]}

    unowned = backend / "test_unowned.py"
    unowned.touch()
    with pytest.raises(ValueError, match="unassigned test files.*test_unowned.py"):
        run_all_test._module_test_files(tmp_path)

    registry.write_text(
        '{"gateway": ["test/backend/gateway"], "shared": ["test/backend/test_unowned.py", '
        '"test/backend/gateway/identity"]}', encoding="utf-8",
    )
    with pytest.raises(ValueError, match="assigned more than once.*test_identity.py"):
        run_all_test._module_test_files(tmp_path)
