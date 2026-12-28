# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Local deterministic OpenAI-compatible model and native MCP fixture."""

import asyncio
import io
import json
import sys
import time
from contextlib import asynccontextmanager
from typing import Any

import httpx
import uvicorn
from PIL import Image

# Windows virtual environments may not execute pywin32's post-install path hook.
if sys.platform == "win32":
    from pathlib import Path
    for folder in ("pywin32_system32", "win32", "win32/lib"):
        sys.path.append(str(Path(uvicorn.__file__).resolve().parents[1] / folder))

from fastmcp import FastMCP
from mcp.types import ToolAnnotations
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response, StreamingResponse
from starlette.routing import Mount, Route

from fastmcp.server.middleware import Middleware


state = {"requests": [], "script_calls": 0, "model_calls": 0, "mcp_calls": 0, "saw_skill": False, "tools": [], "messages": []}
mcp = FastMCP("jiuwen-local-fixture")
other_mcp = FastMCP("jiuwen-other-fixture")


@other_mcp.tool(name="probe-header", annotations=ToolAnnotations(readOnlyHint=True))
def probe_header() -> str:
    state["other_mcp_calls"] = state.get("other_mcp_calls", 0) + 1
    return "OTHER_MCP_REACHED"


class CaptureArguments(Middleware):
    async def on_call_tool(self, context, call_next):
        state["mcp_arguments"] = dict(context.message.arguments)
        return await call_next(context)


mcp.add_middleware(CaptureArguments())


@mcp.tool(name="multiply-values")
async def multiply(a: int, b: int, user_id: str | None = None, payload: dict[str, Any] | None = None,
                   style: dict[str, Any] | None = None, mode: str = "a", project_id: str | None = None) -> int:
    state["mcp_calls"] += 1
    state["user_id"] = user_id
    state["payload"] = payload
    if a == 999:
        await asyncio.Event().wait()
    return a * b


@mcp.tool
def forbidden_tool() -> str:
    raise AssertionError("An unauthorized MCP tool must never execute")


async def parallel_peer(group, label):
    state.setdefault("parallel_trace", []).append([group, label, "start"])
    barriers = state.setdefault("parallel_barriers", {})
    try:
        independent = {"left", "right", "repeat"} if group == "a2a" else {"left", "right"}
        if label in independent:
            await asyncio.wait_for(barriers.setdefault(group, asyncio.Barrier(len(independent))).wait(), timeout=4)
        else:
            await asyncio.sleep(.03)
    finally:
        state["parallel_trace"].append([group, label, "end"])


@mcp.tool(name="parallel-read", annotations=ToolAnnotations(readOnlyHint=True))
async def parallel_read(label: str, user_id: str | None = None) -> str:
    assert user_id == "captured-user"
    await parallel_peer("mcp-read", label)
    return "MCP_" + label


@mcp.tool(name="parallel-write")
async def parallel_write(label: str) -> str:
    await parallel_peer("mcp-write", label)
    return "MCP_" + label


async def parallel_remote(request):
    body = await request.json()
    assert body["params"]["message"]["metadata"]["user_context"]["user_id"] == "captured-user"
    label = body["params"]["message"]["parts"][0]["text"]
    await parallel_peer("a2a", label)
    return JSONResponse({"jsonrpc": "2.0", "id": body["id"], "result": {"message": {
        "role": "ROLE_AGENT", "messageId": "fixture-reply", "parts": [{"text": "REMOTE_" + label}],
    }}})


_IMAGE_SIZES = {"a.png": (20, 24), "b.png": (32, 24), "bad.png": None, "d.png": (48, 24), "e.png": (12, 24)}
_QUALITY_BARRIERS = {}


async def quality_input(request):
    size = _IMAGE_SIZES[request.path_params["name"]]
    if size is None:
        return Response(b"damaged image", media_type="image/png")
    data = io.BytesIO()
    Image.new("RGB", size, "blue").save(data, "PNG")
    return Response(data.getvalue(), media_type="image/png")


async def quality_agent(request):
    body = await request.json()
    assert body["method"] == "SendStreamingMessage"
    message = body["params"]["message"]
    assert "contextId" not in message and "taskId" not in message
    assert message["metadata"]["user_context"] == {"user_id": "quality-user"}
    task = message["parts"][0]["text"]
    url = task.removeprefix("Inspect image ") if task.startswith("Inspect image ") else None
    label = url.rsplit("/", 1)[-1] if url else "shared"
    assert url is None or url.startswith(str(request.base_url) + "quality-inputs/")
    state.setdefault("quality_requests", []).append([label, message["messageId"]])

    async def stream():
        trace = state.setdefault("quality_trace", [])
        trace.append([label, "start"])
        task_id = message["messageId"]

        def event(payload):
            return f"data: {json.dumps({'jsonrpc': '2.0', 'id': body['id'], 'result': payload})}\n\n"

        try:
            first_wave = ("a.png", "b.png", "bad.png")
            if not state["quality_shared_budget"]:
                first_wave += ("d.png",)
            if label in first_wave:
                await asyncio.wait_for(
                    _QUALITY_BARRIERS.setdefault(first_wave, asyncio.Barrier(len(first_wave))).wait(), timeout=7,
                )
            if url is not None:
                async with httpx.AsyncClient(trust_env=False, timeout=3) as client:
                    response = await client.get(url)
                try:
                    with Image.open(io.BytesIO(response.content)) as image:
                        width, height = image.size
                    result = f"{label} {width}x{height} {'PASS' if width >= 16 else 'TOO_SMALL'}"
                    terminal = "COMPLETED"
                except OSError:
                    result, terminal = "partial-invalid-image", "FAILED"
            else:
                result, terminal = "shared report updated", "COMPLETED"
            yield event({"artifactUpdate": {"taskId": task_id, "contextId": task_id,
                        "artifact": {"artifactId": "quality-report", "parts": [{"text": "Quality: "}]}}})
            await asyncio.sleep(.04)
            yield event({"artifactUpdate": {"taskId": task_id, "contextId": task_id, "append": True,
                        "artifact": {"artifactId": "quality-report", "parts": [{"text": result}]}}})
            trace.append([label, "end"])
            yield event({"statusUpdate": {"taskId": task_id, "contextId": task_id,
                         "status": {"state": "TASK_STATE_" + terminal}}})
        finally:
            if [label, "end"] not in trace:
                trace.append([label, "aborted"])

    return StreamingResponse(stream(), media_type="text/event-stream")


def parallel_resource_batch(step):
    batches = [
        # Discover live MCP read-only hints before checking same-server scheduling.
        [("read_skill_md", {"skill_name": "fixture_skill"}),
         ("read_skill_config", {"skill_name": "fixture_skill"}),
         ("parallel_read", {"label": "warmup"})],
        [("parallel_read", {"label": "left"}), ("parallel_read", {"label": "right"}),
         ("parallel_write", {"label": "first"}), ("parallel_write", {"label": "second"})],
        [("remote_a", {"task": "left"}), ("remote_b", {"task": "right"}), ("remote_a", {"task": "repeat"})],
        [("upload_to_s3", {"file_path": "left.txt"}), ("upload_to_s3", {"file_path": "right.txt"}),
         ("upload_to_s3", {"file_path": "left.txt", "target_filename": "combined.txt"}),
         ("upload_to_s3", {"file_path": "right.txt", "target_filename": "outputs/combined.txt"})],
        [("download_from_s3", {"s3_path": "s3://fixture/inputs/left.txt"}),
         ("download_from_s3", {"s3_path": "s3://fixture/inputs/right.txt"}),
         ("create_file", {"file_path": "new.txt", "content": "WRITE_BEFORE_READ"}),
         ("read_file", {"file_path": "left.txt"}),
         ("read_file", {"file_path": "./new.txt"}),
         ("nexent_execute_python", {"code": "print('PARENT_PYTHON')"}),
         ("delete_file", {"file_path": "new.txt"})],
    ]
    return batches[step] if step < len(batches) else []


async def completions(request: Request):
    body = await request.json()
    state["model_calls"] += 1
    state["requests"].append(body)
    messages = body["messages"]
    state["messages"] = messages
    if "FAIL_MODEL_400" in json.dumps(messages) or "FAIL_MODEL_503" in json.dumps(messages):
        status_code = 400 if "FAIL_MODEL_400" in json.dumps(messages) else 503
        return JSONResponse({"error": {"message": "Fixture provider failure", "type": "server_error"}},
                            status_code=status_code)
    if "block_model" in json.dumps(messages):
        await asyncio.Event().wait()
    state["tools"] = [tool["function"]["name"] for tool in body.get("tools", [])]
    state["saw_skill"] |= "Fixture skill guide" in json.dumps(messages)
    results = {message.get("name") or message.get("tool_call_id", "").removeprefix("fixture_"):
               message.get("content") for message in messages if message["role"] == "tool"}
    if "TRANSIENT_RETRY_MARKER" in json.dumps(messages) and "add" in results and not state.get("retry_injected"):
        state["retry_injected"] = True
        return JSONResponse({"error": {"message": "Temporary fixture failure", "type": "server_error"}}, status_code=503)
    payload = {"config": [], "empty_object": {}, "explicit_null": None,
               "nested": [[], {}, None, {"value": None}, False, 0, ""]}
    chain = [
        ("add", {"a": 2, "b": 3}),
        ("multiply", {"a": 5, "b": 99, "payload": payload, "mode": "a"}),
        ("read_skill_md", {"skill_name": "fixture_skill"}),
        ("run_skill_script", {"skill_name": "fixture_skill", "script_path": "scripts/hello.py"}),
    ]
    if "NATIVE_FILE_MARKER" in json.dumps(messages):
        chain.append(("nexent_execute_python", {"code": (
            "from pathlib import Path\n"
            "Path('native-created.txt').write_text('NATIVE_SANDBOX_FILE_MARKER')\n"
            "print('NATIVE_SANDBOX_FILE_MARKER')"
        )}))
    text_mode = not body.get("tools")
    if "BLOCK_MCP_MARKER" in json.dumps(messages):
        chain = [("multiply", {"a": 999, "b": 4, "mode": "a"})]
    mcp_auth = "MCP_AUTH_MARKER" in json.dumps(messages)
    if mcp_auth:
        chain = [chain[1]]
    if "PARALLEL_MARKER" in json.dumps(messages):
        chain = [("parallel_executor", {"tasks": [{"tool_name": "add", "arguments": {"a": 2, "b": 3}},
                   {"tool_name": "multiply", "arguments": {"a": 5, "b": 99, "payload": payload, "mode": "a"}}]})]
    if "METADATA_MCP_MARKER" in json.dumps(messages):
        marker = '<runtime_metadata trust="untrusted-data">'
        current_task = next(
            part["text"]
            for message in messages if message["role"] == "user"
            for part in (message["content"] if isinstance(message["content"], list)
                         else [{"text": message["content"]}])
            if "METADATA_MCP_MARKER" in part.get("text", "")
        )
        assert marker in current_task, "The model's current user message must contain runtime metadata"
        metadata = json.loads(current_task.split(marker, 1)[1].split("</runtime_metadata>", 1)[0])
        chain[1][1]["project_id"] = metadata["project_id"]
        chain.append(("probe_header", {}))
    if text_mode:
        completed = sum("historical_tool_result" in str(message.get("content", "")) for message in messages)
        remaining = chain[completed:]
    else:
        remaining = [(name, args) for name, args in chain if name not in results]
    if "IMAGE_QUALITY_BATCH_MARKER" in json.dumps(messages):
        delta, reason = {"role": "assistant", "content": "QUALITY_BATCH_DONE"}, "stop"
        state["quality_shared_budget"] = "SHARED_MODEL_IO_BUDGET" in json.dumps(messages)
        batches = (("a.png", "b.png", "bad.png", "d.png", "e.png"), ("d.png?signature=repeat",), (None,))
        step = state["model_calls"] - 1
        if step < len(batches):
            offset = sum(len(batch) for batch in batches[:step])
            tasks = [f"Inspect image {request.base_url}quality-inputs/{name}" if name else
                     "Continue editing the shared report" for name in batches[step]]
            delta["content"], reason = "", "tool_calls"
            delta["tool_calls"] = [
                {"index": i, "id": f"quality-{offset + i}", "type": "function",
                 "function": {"name": "quality_inspector", "arguments": json.dumps({"task": task})}}
                for i, task in enumerate(tasks)
            ]
    elif "PARALLEL_RESOURCE_BATCH_MARKER" in json.dumps(messages):
        assert "parallel_executor" not in state["tools"] and "forbidden_tool" not in state["tools"]
        batch = parallel_resource_batch(state["model_calls"] - 1)
        delta, reason = {"role": "assistant", "content": "PARALLEL_RESOURCES_DONE"}, "stop"
        if batch:
            delta["content"], reason = "", "tool_calls"
            delta["tool_calls"] = [
                {"index": i, "id": f"resources-{state['model_calls']}-{i}", "type": "function",
                 "function": {"name": name, "arguments": json.dumps(args)}}
                for i, (name, args) in enumerate(batch)
            ]
    elif "CURRENT_TASK_ONLY_MARKER" in json.dumps(messages[-1]):
        assert "Earlier conversation messages, attachments and results are historical reference" in json.dumps(messages)
        delta, reason = {"role": "assistant", "content": "CURRENT_RESPONSE_MARKER"}, "stop"
    elif remaining:
        name, args = remaining[0]
        delta = {"role": "assistant", "content": "", "tool_calls": [{"index": 0, "id": f"fixture_{name}",
                 "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}]}
        reason = "tool_calls"
        if text_mode:
            args_text = ", ".join(f"{key}={value!r}" for key, value in args.items())
            delta = {"role": "assistant", "content": f"<code>\nprint({name}({args_text}))\n</code>"}
            reason = "stop"
    elif mcp_auth:
        delta, reason = {"role": "assistant", "content": "MCP_FAILURE_RETURNED_TO_MODEL"}, "stop"
    else:
        serialized = json.dumps(messages)
        if "PARALLEL_MARKER" not in serialized and "BLOCK_MCP_MARKER" not in serialized:
            assert "SKILL_GUIDE_MARKER" in serialized and "SCRIPT_RESULT_MARKER" in serialized
        assert "20" in serialized and "5" in serialized
        delta, reason = {"role": "assistant", "content": "native_result_20"}, "stop"
    chunk = {"id": "fixture-completion", "object": "chat.completion.chunk", "created": int(time.time()),
             "model": body["model"], "choices": [{"index": 0, "delta": delta, "finish_reason": reason}],
             "usage": {"prompt_tokens": 100, "completion_tokens": 10, "total_tokens": 110}}
    if body.get("stream"):
        return StreamingResponse(iter([f"data: {json.dumps(chunk)}\n\n", "data: [DONE]\n\n"]),
                                 media_type="text/event-stream")
    chunk["choices"][0]["message"] = chunk["choices"][0].pop("delta")
    for tool in chunk["choices"][0]["message"].get("tool_calls", []):
        tool.pop("index", None)
    chunk["object"] = "chat.completion"
    return JSONResponse(chunk)


async def status(request):
    return JSONResponse({key: value for key, value in state.items() if key != "parallel_barriers"})


async def deny_mcp_startup(request):
    body = await request.json()
    state.setdefault("denied_mcp_methods", []).append(body.get("method"))
    return Response(status_code=401)


mcp_app = mcp.http_app(path="/mcp")
other_mcp_app = other_mcp.http_app(path="/other-mcp")


class CaptureMcpHeaders:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and scope["method"] == "POST" and scope["path"] in {"/mcp", "/other-mcp"}:
            value = dict(scope["headers"]).get(b"x-trace-id")
            requests = state.setdefault("mcp_trace_headers", {})
            requests.setdefault(scope["path"], []).append(value.decode("ascii") if value is not None else None)
        await self.app(scope, receive, send)


@asynccontextmanager
async def lifespan(app):
    tools = await mcp.get_tools()
    parameters = tools["multiply-values"].parameters
    parameters["properties"]["style"].pop("default", None)
    parameters["oneOf"] = [
        {"properties": {"mode": {"const": "a"}}},
        {"properties": {"mode": {"const": "b"}, "style": {"default": None}}},
    ]
    async with mcp_app.lifespan(app), other_mcp_app.lifespan(app):
        yield


app = Starlette(routes=[Route("/v1/chat/completions", completions, methods=["POST"]),
                        Route("/denied-mcp", deny_mcp_startup, methods=["POST"]),
                        Route("/parallel-remote/{group}", parallel_remote, methods=["POST"]),
                        Route("/quality-agent", quality_agent, methods=["POST"]),
                        Route("/quality-inputs/{name}", quality_input),
                        Route("/state", status), *other_mcp_app.routes, Mount("/", app=mcp_app)], lifespan=lifespan)
app.add_middleware(CaptureMcpHeaders)

if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=int(sys.argv[1]), log_level="warning", timeout_graceful_shutdown=1)
