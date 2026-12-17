# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Regression checks for run-owned files and post-script synchronization."""

import io
import tarfile
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from nexent.core.agents.resources.provider import AgentResources
from nexent.core.agents.resources.workspace import SandboxWorkspace
from nexent.core.agents.sandbox.config import SandboxConfig, SandboxLevel
from nexent.core.concurrency.cancellation import RunTerminated
from nexent.core.tools.run_skill_script_tool import RunSkillScriptTool
from nexent.core.utils.observer import MessageObserver


@pytest.fixture
def resources(tmp_path):
    run = tmp_path / "run"
    run.mkdir()
    config = SandboxConfig(level=SandboxLevel.DOCKER)
    provider = AgentResources(MessageObserver(), [], Event(), sandbox_config=config, workspace_path=str(run))
    provider.agent = SimpleNamespace(tools={"upload_to_s3": Mock(uploaded_paths=set())}, python_executor=None)
    return provider


def test_root_tmp_is_private_but_outputs_including_nested_tmp_are_publishable(resources, tmp_path):
    root = tmp_path / "run"
    resources.workspace_mapping = SandboxWorkspace(root, "/workspace/run")
    for name in ("tmp/library/cache.csv", "outputs/report.csv", "outputs/tmp/example.csv"):
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("test")
    resources._finalize_file_workspace()
    uploader = resources.agent.tools["upload_to_s3"]
    assert sorted(call.args[1] for call in uploader.forward.call_args_list) == [
        "outputs/report.csv", "outputs/tmp/example.csv",
    ]
    for prefix in (root.as_posix(), "/workspace/run"):
        with pytest.raises(ValueError, match="not a run output"):
            resources._resolve_skill_artifact_path(f"{prefix}/tmp/library/cache.csv")
        assert resources._resolve_skill_artifact_path(f"{prefix}/outputs/report.csv") == str(root / "outputs/report.csv")


def test_outputs_link_to_run_tmp_is_not_an_artifact(resources, tmp_path):
    root = tmp_path / "run"
    (root / "tmp").mkdir()
    (root / "outputs").mkdir()
    private = root / "tmp/private.csv"
    private.write_text("private")
    alias = root / "outputs/report.csv"
    try:
        alias.symlink_to(private)
    except OSError:
        pytest.skip("Host cannot create symlinks")
    resources._finalize_file_workspace()
    resources.agent.tools["upload_to_s3"].forward.assert_not_called()
    with pytest.raises(ValueError, match="not a run output"):
        resources._resolve_skill_artifact_path(str(alias))


def bind_script(resources, mocker, result, **kwargs):
    tool = RunSkillScriptTool(authorized_skill_names=["demo"], **kwargs)
    mocker.patch.object(tool, "_get_skill_manager")
    runner = Mock(return_value=result, execution_backend="docker")
    mocker.patch.object(resources, "_get_sandbox_script_runner", return_value=runner)
    resources._bind_sandbox_skill_scripts([tool], facts=Mock())
    return tool


def test_script_ignores_archive_symlink_and_keeps_regular_outputs(resources, tmp_path, mocker):
    if tmp_path.drive:
        pytest.skip("Docker archive transfer requires a POSIX workspace")
    archive = io.BytesIO()
    with tarfile.open(fileobj=archive, mode="w") as tar:
        link = tarfile.TarInfo("run/node_modules/.bin/tool")
        link.type = tarfile.SYMTYPE
        link.linkname = "../tool"
        tar.addfile(link)
        entry = tarfile.TarInfo("run/outputs/total.csv")
        entry.size = 3
        tar.addfile(entry, io.BytesIO(b"800"))
    container = Mock()
    container.get_archive.return_value = ([archive.getvalue()], {})
    resources._sandbox_script_container = container
    tool = bind_script(resources, mocker, "SCRIPT OUTPUT: total=800")
    assert tool.forward("demo", "report.py") == "SCRIPT OUTPUT: total=800"
    assert not (tmp_path / "run/node_modules/.bin/tool").is_symlink()
    assert (tmp_path / "run/outputs/total.csv").read_bytes() == b"800"


@pytest.mark.parametrize("raise_errors", [False, True])
def test_failed_pull_preserves_script_result_without_publishing_stale_files(resources, mocker, caplog, raise_errors):
    uploader = Mock()
    tool = bind_script(resources, mocker, "SCRIPT OUTPUT: total=800", artifact_uploader=uploader)
    pull = mocker.patch.object(resources, "_pull_file_workspace_from_sandbox", side_effect=OSError("offline"))
    extract = mocker.patch.object(tool, "_extract_file_artifacts", return_value=[{"absolute_path": "old.csv"}])
    assert tool.execute("demo", "report.py", raise_execution_errors=raise_errors) == "SCRIPT OUTPUT: total=800"
    pull.assert_called_once_with(strict=True)
    assert "OSError" in caplog.text
    extract.assert_not_called()
    uploader.assert_not_called()


def test_cancelled_post_script_check_still_interrupts(resources, mocker):
    tool = bind_script(resources, mocker, "success")
    mocker.patch.object(resources, "_pull_file_workspace_from_sandbox", side_effect=RunTerminated())
    with pytest.raises(RunTerminated):
        tool.forward("demo", "report.py")
