# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import json
from pathlib import PurePosixPath
from types import SimpleNamespace

import pytest
from openjiuwen.core.foundation.llm.schema.message import ToolMessage
from openjiuwen.core.foundation.tool.mcp.base import McpToolResult
from openjiuwen.core.single_agent.ability_manager import AbilityManager
from openjiuwen.core.single_agent.rail.base import ToolCallInputs
from smolagents.agents import AgentError

from nexent.core.agents.cores.jiuwen.tool_results import ToolResultRail
from nexent.core.agents.resources.workspace import SandboxWorkspace
from nexent.core.agents.sandbox_callbacks import SandboxCallbackPublicError
from nexent.core.tools.upload_to_s3_tool import UploadToS3Tool
from test.sdk.core.agents.test_jiuwen_errors import adapter  # noqa: F401


@pytest.mark.asyncio
@pytest.mark.parametrize("name", ["local", "remote", "nexent_execute_python"])
async def test_tool_authored_failure_preserves_output(adapter, mocker, name):
    adapter.context_bridge = mocker.Mock()
    adapter._tool_result_rail_enabled = True
    rail = ToolResultRail(adapter._complete_native_tool_result)
    call = SimpleNamespace(id="provider", name=name)
    output = "stdout:\n  before failure\n\nstderr:\n错误 details\n"

    with pytest.raises(SandboxCallbackPublicError):
        with adapter._observe_tool(name, {}, provider_call_id="provider"):
            raise SandboxCallbackPublicError(output)

    error = AbilityManager._build_execution_error(call, f"Tool execution error: {output}")
    await rail.after_tool_call(SimpleNamespace(inputs=ToolCallInputs(tool_call=call), exception=error))
    assert error.tool_message.content == output

    events = [json.loads(item) for item in adapter.run_info.observer.get_cached_message()]
    results = [event for event in events if event["type"] == "tool_result"]
    assert len(results) == 1
    assert results[0]["result"] == output
    assert results[0]["is_error"] is True
    assert results[0]["provider_call_id"] == "provider"
    assert adapter.context_bridge.completed_tool.call_args.args[1] == output


@pytest.mark.parametrize("with_mapping", [False, True])
def test_upload_rejection_is_visible_in_tool_result(adapter, tmp_path, with_mapping):
    tool = UploadToS3Tool(workspace_path=str(tmp_path), user_id="test", minio_client=object())
    if with_mapping:
        tool.workspace_mapping = SandboxWorkspace(tmp_path, PurePosixPath("/workspace"))
    path = "/tmp/drawio_task/generated.png"

    with pytest.raises(SandboxCallbackPublicError):
        with adapter._observe_tool(tool.name, {"file_path": path}):
            tool.forward(path)

    events = [json.loads(item) for item in adapter.run_info.observer.get_cached_message()]
    result = next(event for event in events if event["type"] == "tool_result")
    assert result["is_error"] is True
    assert path not in result["result"]
    assert "outputs directory" in result["result"]
    assert "must be within the workspace" in result["result"]
    assert str(tmp_path) not in result["result"]


@pytest.mark.asyncio
@pytest.mark.parametrize("name,payload", [
    ("local", {"error": "Invalid directory", "stdout": "  partial\n", "stderr": "details\n"}),
    ("remote", McpToolResult(success=False, data={"result": "mcp stderr\n"}, error="mcp stderr\n")),
])
async def test_structured_failure_reaches_model_and_chat(adapter, name, payload):
    adapter._tool_result_rail_enabled = True
    rail = ToolResultRail(adapter._complete_native_tool_result)
    call = SimpleNamespace(id="provider", name=name)
    with adapter._observe_tool(name, {}, provider_call_id=call.id):
        adapter._resource_result(payload)

    message = ToolMessage(content="renderer omitted fields", tool_call_id=call.id)
    await rail.after_tool_call(SimpleNamespace(
        inputs=ToolCallInputs(tool_call=call, tool_msg=message), exception=None,
    ))
    events = [json.loads(item) for item in adapter.run_info.observer.get_cached_message()]
    result, = [event for event in events if event["type"] == "tool_result"]
    assert result["is_error"] is True
    assert result["content"] == message.content
    assert json.loads(message.content) == (payload.model_dump() if isinstance(payload, McpToolResult) else payload)


@pytest.mark.asyncio
@pytest.mark.parametrize("logs", [None, "", "  before failure\nstderr line\n"])
async def test_python_tool_uses_only_the_kernel_execution_output(adapter, mocker, logs):
    adapter.resources = SimpleNamespace(agent=SimpleNamespace(python_executor=mocker.Mock()))
    adapter.resource_bridge = mocker.Mock()
    adapter.native_agent = mocker.Mock()
    mocker.patch.object(adapter, "_business_handler", side_effect=lambda _name, execute, **_options: execute)

    error = AgentError("ValueError: execution failed", mocker.Mock())
    if logs is not None:
        error.execution_logs = logs
    mocker.patch("nexent.core.agents.sandbox.execution._execute_with_tool_context", side_effect=error)

    adapter._bind_text_executor()
    tool = adapter.native_agent.ability_manager.add_ability.call_args.args[1]
    if logs is None:
        with pytest.raises(AgentError) as caught:
            await tool.invoke({"code": "raise ValueError()"})
        assert caught.value is error
    else:
        expected = f"{logs}\n\n{error}" if logs else str(error)
        with pytest.raises(SandboxCallbackPublicError) as caught:
            await tool.invoke({"code": "raise ValueError()"})
        assert caught.value.public_message == expected


def test_upload_invalid_target_reports_its_validation_error(tmp_path):
    (tmp_path / "input.txt").write_text("fixture", encoding="utf-8")
    tool = UploadToS3Tool(workspace_path=str(tmp_path), user_id="user", run_id="test", minio_client=object())

    with pytest.raises(SandboxCallbackPublicError, match="Target filename must stay within the output prefix"):
        tool.forward("input.txt", "../invalid.txt")


def test_storage_rejection_preserves_internal_detail_without_publishing_it(adapter, mocker, tmp_path):
    (tmp_path / "input.txt").write_text("fixture", encoding="utf-8")
    client = mocker.Mock()
    client.upload_fileobj.return_value = False, "storage unavailable: private service detail"
    tool = UploadToS3Tool(workspace_path=str(tmp_path), user_id="user", run_id="test", minio_client=client)

    with pytest.raises(SandboxCallbackPublicError, match="storage unavailable"):
        with adapter._observe_tool(tool.name, {"file_path": "input.txt"}):
            tool.forward("input.txt")

    events = [json.loads(item) for item in adapter.run_info.observer.get_cached_message()]
    result = next(event for event in events if event["type"] == "tool_result")
    assert "S3 storage rejected the upload" in result["result"]
    assert "private service detail" not in result["result"]
