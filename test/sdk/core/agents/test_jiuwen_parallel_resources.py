# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import asyncio
import json
from concurrent.futures import Future
from types import SimpleNamespace

import pytest
from openjiuwen.core.foundation.llm import ToolCall
from openjiuwen.core.foundation.tool import ToolCard
from openjiuwen.core.foundation.tool.mcp.base import McpToolCard
from test_jiuwen_parallel_sandbox import run_info

from nexent.core.agents.cores.jiuwen.adapter import JiuwenAdapter
from nexent.core.agents.cores.jiuwen.collaboration import _CollaborationAbilityManager, is_parallel_dispatch
from nexent.core.agents.cores.jiuwen.mcp import _ObservedMCPTool
from nexent.core.agents.cores.jiuwen.parallel import ResourceAccess, file_accesses, remote_endpoint, workspace_access
from nexent.core.agents.sandbox.config import SandboxLevel
from nexent.core.concurrency import RunCancellationScope
from nexent.core.tools.create_file_tool import CreateFileTool
from nexent.core.tools.delete_directory_tool import DeleteDirectoryTool
from nexent.core.tools.download_from_s3_tool import DownloadFromS3Tool
from nexent.core.tools.list_directory_tool import ListDirectoryTool
from nexent.core.tools.upload_to_s3_tool import UploadToS3Tool


@pytest.fixture
def workspace(tmp_path):
    storage = SimpleNamespace(default_bucket="files")
    (tmp_path / "outputs").mkdir()
    resources = SimpleNamespace(sandbox_config=None, _sandbox_containers=lambda: [],
                                _uses_shared_file_workspace=lambda: False)
    return SimpleNamespace(
        root=tmp_path, resources=resources,
        create=CreateFileTool(init_path=str(tmp_path / "outputs")),
        listing=ListDirectoryTool(init_path=str(tmp_path / "outputs")),
        download=DownloadFromS3Tool(workspace_path=str(tmp_path), minio_client=storage),
        upload=UploadToS3Tool(workspace_path=str(tmp_path), minio_client=storage, user_id="user", run_id="run"),
    )


def test_file_footprints_match_workspace_aliases_and_storage_defaults(workspace):
    output = workspace.root / "outputs" / "example.txt"
    output.write_text("before")
    files = workspace.resources
    write, = file_accesses("CreateFileTool", workspace.create, {"file_path": "./example.txt"}, files)
    directory, = file_accesses("ListDirectoryTool", workspace.listing, {}, files)
    sources = file_accesses("UploadToS3Tool", workspace.upload, {"file_path": "example.txt"}, files)
    download, read_object = file_accesses("DownloadFromS3Tool", workspace.download, {
        "s3_path": "workspace/user/run/outputs/example.txt", "local_filename": "outputs/example.txt",
    }, files)
    assert write.key == download.key == output.resolve()
    assert directory.conflicts(write) and write.conflicts(sources[0])
    assert sources[-1].conflicts(read_object)
    assert not write.conflicts(workspace_access(output.with_name("other.txt"), write=True))
    remove_dir, = file_accesses("DeleteDirectoryTool", DeleteDirectoryTool(init_path=str(workspace.root)),
                                {"directory_path": "outputs"}, files)
    assert remove_dir.conflicts(sources[0]) and remove_dir.conflicts(write)


@pytest.mark.parametrize("kubernetes", [True, False])
def test_whole_workspace_sync_is_exclusive(workspace, kubernetes):
    files = workspace.resources
    files.sandbox_config = SimpleNamespace(level=SandboxLevel.KUBERNETES) if kubernetes else None
    files._sandbox_containers = lambda: [object()]
    assert file_accesses("DownloadFromS3Tool", workspace.download, {"s3_path": "key"}, files) is None
    assert file_accesses("UploadToS3Tool", workspace.upload, {"file_path": "missing.txt"}, files) is None


def test_archive_snapshot_excludes_file_reads_and_writes_but_not_other_scripts(tmp_path):
    snapshot = workspace_access(tmp_path, write=True, shared_execution=True)
    target = tmp_path / "outputs/example.txt"
    assert not snapshot.conflicts(snapshot)
    assert snapshot.conflicts(workspace_access(target))
    assert workspace_access(tmp_path, shared_execution=True).conflicts(workspace_access(target, write=True))


def test_mcp_read_only_hint_and_normalized_remote_identity():
    endpoint = remote_endpoint("HTTPS://Fixture.Invalid:443/api/./mcp/?token=a")
    assert endpoint == remote_endpoint("https://fixture.invalid/api/mcp?token=b")
    assert remote_endpoint("https://fixture.invalid:bad/api") is None
    client = SimpleNamespace(server_url="https://fixture.invalid/api/mcp")
    reads = _ObservedMCPTool(client, McpToolCard(name="lookup", server_name="fixture",
                             properties={"mcp_read_only": True}), None, None).parallel_access
    writes = _ObservedMCPTool(client, McpToolCard(name="mutate", server_name="fixture"), None, None).parallel_access
    assert reads == ResourceAccess("remote", endpoint)
    assert not reads.conflicts(reads) and writes.conflicts(reads) and writes.conflicts(writes)
    assert not writes.conflicts(ResourceAccess("remote", remote_endpoint("https://other.invalid/api/mcp"), True))


def test_mcp_cannot_parallelize_an_unrecognized_endpoint():
    client = SimpleNamespace(server_url="ftp://fixture.invalid/mcp")
    card = McpToolCard(name="lookup", server_name="fixture", properties={"mcp_read_only": True})

    assert _ObservedMCPTool(client, card, None, None).parallel_access is None


@pytest.mark.asyncio
async def test_native_scheduler_orders_aliases_recomputes_targets_and_retains_ids(tmp_path):
    manager = _CollaborationAbilityManager("test")
    manager.resource_accesses["file"] = lambda args: (workspace_access(tmp_path / args["path"], write=True),)
    cards = {name: ToolCard(name=name, parallel_safe=name != "python") for name in ("file", "read", "python")}
    calls = [ToolCall(id=call_id, name=name, type="function", arguments=json.dumps(args)) for call_id, name, args in (
        ("a", "file", {"path": "shared.txt"}), ("b", "read", {}), ("c", "file", {"path": "./shared.txt"}),
        ("d", "file", {}), ("e", "python", {}), ("f", "file", {"path": "new.txt"}),
    )]
    peer_started = asyncio.Event()
    trace = []

    async def handler(call):
        trace.append((call.id, "start", is_parallel_dispatch(call.id)))
        if call.id == "a":
            await asyncio.wait_for(peer_started.wait(), timeout=2)
        elif call.id == "b":
            peer_started.set()
        trace.append((call.id, "finish", is_parallel_dispatch(call.id)))
        return call.id

    started = []
    assert await manager._execute_parallel_tool_tasks(
        calls, [handler(call) for call in calls], cards, on_task_started=started.append,
    ) == [call.id for call in calls]
    assert len(started) == len(calls)
    assert trace.index(("b", "start", True)) < trace.index(("a", "finish", True))
    assert trace[4:] == [(name, event, False) for name in "cdef" for event in ("start", "finish")]
    assert not is_parallel_dispatch("a")


@pytest.mark.asyncio
@pytest.mark.parametrize("already_running", [False, True])
async def test_file_timeout_does_not_release_conflicts_while_worker_is_active(mocker, already_running):
    adapter = JiuwenAdapter(run_info())
    adapter.scope = RunCancellationScope(adapter.run_info.stop_event)
    adapter.resources = mocker.Mock()
    adapter.manager = mocker.Mock()
    future = Future()
    if already_running:
        assert future.set_running_or_notify_cancel()
    adapter.manager.submit.return_value = SimpleNamespace(future=future, execution_id="workspace-operation")
    handler = adapter._business_handler("create_file", mocker.Mock(), workspace_operation=True)
    task = asyncio.create_task(handler(file_path="shared.txt"))
    await asyncio.sleep(0)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    adapter.manager.cancel.assert_called_once()
    assert adapter.scope.cancelled is already_running
    if already_running:
        with pytest.raises(asyncio.CancelledError):
            await handler(file_path="shared.txt")
        assert adapter.manager.submit.call_count == 1
        future.set_result("finished")
    adapter._close_resources()
    if already_running:
        adapter.resources.close.assert_called_once_with(publish_outputs=False)
    else:
        adapter.resources.close.assert_called_once_with()
