# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Controlled real HTTP/SSE fixtures for Jiuwen model bridge runtime cases."""

import asyncio
import json
import tomllib
from contextlib import asynccontextmanager
from importlib import import_module, metadata
from pathlib import Path

import pytest
from packaging.requirements import Requirement

from nexent.core.model_service.profiles.composition import compose_provider_model_policy
from nexent.core.model_service.profiles.contracts import VersionedReference
from nexent.core.model_service.profiles.outlet_resolution import construct_resolved_model_profile
from nexent.core.model_service.profiles.resolved_profile import ConnectionRules, ContextConfiguration, OutletConnection
from nexent.core.model_service.profiles.resolver import load_profile_catalog
from nexent.core.model_service.registry import model_service_references
from shared.asset_registry import AssetDependencyError


@pytest.fixture(scope="module")
def jiuwen_a2a_runtime():
    """Report a stale Python environment before running native/A2A assertions."""
    backend = Path(__file__).resolve().parents[3] / "backend" / "pyproject.toml"
    project = tomllib.loads(backend.read_text(encoding="utf-8"))["project"]
    requirements = map(Requirement, project["dependencies"])
    required = next(requirement for requirement in requirements if requirement.name == "openjiuwen")
    try:
        version = metadata.version(required.name)
    except metadata.PackageNotFoundError:
        version = None
    if version is None or version not in required.specifier:
        raise AssetDependencyError(
            "python", "jiuwen-a2a",
            detail=f"Install the checkout's {required} with all-a2a support in the test runtime "
            f"(installed Jiuwen: {version or 'missing'})",
        )
    try:
        import_module("openjiuwen.extensions.a2a.a2a_client")
    except ImportError as exc:
        raise AssetDependencyError(
            "python", "jiuwen-a2a",
            detail=f"Install the complete {required} dependency set in the test runtime: {exc}",
        ) from exc


def profile_for(url, protocol):
    """Construct a real resolved profile using the upstream public catalog."""
    registry = dict(model_service_references())
    catalog = load_profile_catalog()
    bindings = {key: registry[key][0].model_dump() for key in (
        "protocol", "auth", "adapter", "code_converter", "native_converter",
    )}
    policy = compose_provider_model_policy(
        catalog, provider_key="alibaba-cn", request_model_id="qwen3.5-plus", model_profile_key=None,
        base_bindings=bindings, base_instruction=VersionedReference(ref="system_only_v1", version=1),
        registered_references=registry, submitted_values={"enable_thinking": False},
    )
    profile = construct_resolved_model_profile(
        policy, catalog, tenant_id="spike-tenant", display_name="spike-outlet", model_type="llm",
        provider_id="alibaba", connection=OutletConnection(
            base_url=url + "/v1", ssl_verify=True, timeout_seconds=5, concurrency_limit=None,
            credential_ref={"kind": "model_record", "model_id": None},
        ), connection_rules=ConnectionRules(
            credential_kind="model_record", relative_path="/chat/completions", method="POST", headers={},
        ), context_configuration=ContextConfiguration(
            output_reserve_tokens=None, tokenizer_family=None, capacity_source="profile",
            capability_profile_version=None,
        ), registered_references=registry,
    )
    data = profile.model_dump()
    data["outlet_id"] = 7
    data["connection"]["credential_ref"]["model_id"] = 7
    if protocol != "native":
        data["capabilities"]["tools"]["status"] = "unsupported" if protocol == "text" else "unknown"
    return type(profile).model_validate(data)


@asynccontextmanager
async def provider(scenario, protocol, *, scheduled_proposal=None, native_arguments=(), native_tool="add"):
    """Real local HTTP/SSE, single event loop, no external credentials or threads."""
    state = {"requests": [], "server_errors": [], "first_fragment_no_tool": None, "tool_calls": []}

    async def handle(reader, writer):
        try:
            headers = await reader.readuntil(b"\r\n\r\n")
            size = int(next(line.split(b":", 1)[1] for line in headers.split(b"\r\n")
                            if line.lower().startswith(b"content-length:")))
            body = json.loads(await reader.readexactly(size))
            state["requests"].append(body)
            first = (len(state["requests"]) == 1 or scenario == "bad_args"
                     or (scenario == "transient" and len(state["requests"]) == 2))
            if (scenario == "unavailable" or scenario == "transient" and len(state["requests"]) == 1
                    or scenario == "transient_after_tool" and len(state["requests"]) == 2):
                writer.write(b"HTTP/1.1 503 Service Unavailable\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
                await writer.drain()
                return
            if scenario.startswith("turn_metrics_") and first:
                failure = json.dumps({
                    "error": {"message": "Mock retry", "type": "server_error"},
                    "usage": {"prompt_tokens": 10, "completion_tokens": 2, "total_tokens": 12,
                              "prompt_tokens_details": {"cached_tokens": 0}},
                }).encode()
                writer.write(b"HTTP/1.1 503 Service Unavailable\r\nContent-Type: application/json\r\nContent-Length: "
                             + str(len(failure)).encode() + b"\r\nConnection: close\r\n\r\n" + failure)
                await writer.drain()
                return
            if scenario == "auth":
                payload = json.dumps({"error": {"message": "fixture authentication failure", "type": "auth"}}).encode()
                writer.write(b"HTTP/1.1 401 Unauthorized\r\nContent-Type: application/json\r\nContent-Length: "
                             + str(len(payload)).encode() + b"\r\nConnection: close\r\n\r\n" + payload)
                await writer.drain()
                return
            call = {"id": "provider-call-1", "type": "function", "function": {
                "name": native_tool, "arguments": '{"a":2,"b":3}' if scenario != "bad_args" else '{"a":',
            }}
            if native_arguments:
                ordinal = len(state["requests"])
                first = ordinal <= len(native_arguments)
                if first:
                    call["id"] = f"provider-call-{ordinal}"
                    call["function"]["arguments"] = native_arguments[ordinal - 1]
            if scenario.startswith("turn_metrics_"):
                content = "<final_answer>done</final_answer>" if scenario.endswith("smolagents") else "done"
                calls = []
            elif scenario == "artifact":
                content, calls = '<final_answer>\n<skill>\nExample <code>print(1)</code>\n</skill>\n<file path="scripts/example.py">\nprint(1)\n</file>\n<summary>\ndone\n</summary>\n</final_answer>', []
            elif scenario == "cancel":
                content, calls = "PARTIAL_BEFORE_CANCEL", []
            elif scenario == "plain":
                content, calls = "Example only: ```python\nadd(2, 3)\n```", []
            elif protocol != "native" and first:
                content = "<code>\nresult = add(a=2, b=3)\nprint(result)\n</code>"
                if scenario == "truncated":
                    content = "<code>\nadd(a=2, b=3)"
                elif scenario == "ambiguous":
                    content += "\n<code>add(a=2,b=3)"
                calls = []
            elif protocol == "native" and first:
                content, calls = "", [call]
            else:
                content, calls = "SPIKE_FINAL_RESULT_5", []
                if scenario == "echo_history":
                    content = ('<completed_action_history read_only="true">MODEL_PRIVATE_HISTORY'
                               '{"tool":"add","arguments":{"a":2,"b":3}}</completed_action_history>'
                               '<final_answer>SPIKE_FINAL_RESULT_5</final_answer>')
            if scenario == "portable" and not first:
                answer = '{"total":5}'
                content = f"<final_answer>{answer}</final_answer>" if protocol == "code" else answer
            elif scenario == "portable_unauthorized":
                call["function"]["name"] = "unapproved_tool"
                content, calls = "", [call]
            if scheduled_proposal is not None:
                request, question = scheduled_proposal
                if first and protocol == "native":
                    call["function"].update(
                        name="create_scheduled_task_proposal",
                        arguments=json.dumps({"request_text": request}, ensure_ascii=False),
                    )
                    content, calls = "", [call]
                elif first:
                    content = (
                        f"<code>\nresult = create_scheduled_task_proposal(request_text={request!r})\n"
                        "print(result)\n</code>"
                    )
                else:
                    content = f"<final_answer>{question}</final_answer>" if protocol == "code" else question
            if scenario == "creator" and first:
                code = 'print(\'<nl2a>{"subtype":"requirement_clarification","agent_id":42,"questions":[]}</nl2a>\')'
                content = "" if protocol == "native" else "<code>" + code + "</code>"
                calls = [{"id": "creator-call", "type": "function", "function": {
                    "name": "nexent_execute_python", "arguments": json.dumps({"code": code}),
                }}] if protocol == "native" else []
                call = calls[0] if calls else call
            if scenario == "creator_mcp":
                content = "" if protocol == "native" else (
                    '<code>print(nl2a_wrapper(agent_id=42, subtype="requirement_clarification"))</code>'
                )
                calls = [{"id": "creator-mcp", "type": "function", "function": {
                    "name": "nl2a_wrapper", "arguments": '{"agent_id":42,"subtype":"requirement_clarification"}'}},
                    {"id": "forbidden-after-card", "type": "function", "function": {
                        "name": "forbidden_effect", "arguments": '{}'}}] if protocol == "native" else []
                call = calls[0] if calls else call
            if scenario.startswith("clarify"):
                questions = [{"id": "birth", "type": "text", "title": "Please provide your birth date", "required": True}]
                if scenario == "clarify_text_options" and (
                    first or "Remove options and allow_other from every question with type text." not in json.dumps(body)
                ):
                    questions[0]["allow_other"] = True
                    questions[0]["options"] = [{"id": "unknown", "label": "Unknown"}]
                if scenario == "clarify_workbench_text":
                    questions = [{"id": "workbench_creation_mode", "type": "single_choice", "title": "Create an Agent?",
                        "options": [{"id": "agent_create", "label": "Create"},
                                    {"id": "continue_chat", "label": "Continue chat"}]}]
                    if not first:
                        questions[0]["creation_request"] = "Summarize the supplied research reports."
                if scenario == "clarify_bad":
                    questions = []
                if scenario == "clarify_workbench_text" and first:
                    content, calls = "Choose a mode.\n" + json.dumps({"questions": questions}), []
                elif scenario == "clarify_answered":
                    content, calls = "ANSWER_USING_SUPPLIED_BIRTH_DATE", []
                elif protocol == "native":
                    name = next((tool["function"]["name"] for tool in body.get("tools", [])
                                 if "ask_user" in tool["function"]["name"]), "ask_user")
                    calls = [{"id": "clarify-call", "type": "function", "function": {
                        "name": name, "arguments": json.dumps({"questions": questions})}}]
                    if scenario == "clarify_mixed":
                        calls.append(call)
                    content = ""
                    call = calls[0]
                else:
                    action = "ask_user(questions=" + repr(questions) + ")"
                    if scenario == "clarify_mixed":
                        action = "add(a=2,b=3); " + action
                    content, calls = "<code>" + action + "</code>", []
            finish = "tool_calls" if calls else "stop"
            if scenario == "unknown_finish":
                finish = "mystery_control"
            if body.get("stream"):
                writer.write(b"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\nConnection: close\r\n\r\n")
                usage = {"prompt_tokens": 3, "completion_tokens": 2, "total_tokens": 5}
                if scenario.startswith("turn_metrics_"):
                    usage.update(prompt_cache_hit_tokens=2, prompt_cache_miss_tokens=1)
                async def frame(delta, finish_reason=None):
                    value = {"id": "fixture-response", "object": "chat.completion.chunk", "model": body["model"],
                             "choices": [{"index": 0, "delta": delta, "finish_reason": finish_reason}]}
                    if (scenario == "duplicate_usage" or scenario.startswith("turn_metrics_")) and finish_reason:
                        value["usage"] = usage
                    writer.write(("data: " + json.dumps(value) + "\n\n").encode())
                    await writer.drain()
                if calls:
                    await frame({"tool_calls": [{"index": 0, "id": call["id"], "type": "function", "function": {
                        "name": call["function"]["name"], "arguments": call["function"]["arguments"][:len(call["function"]["arguments"])//2],
                    }}]})
                    await asyncio.sleep(0.02)
                    state["first_fragment_no_tool"] = not state["tool_calls"]
                    if scenario == "broken_stream":
                        return
                    if scenario == "empty_call_id":
                        await frame({"tool_calls": [{"index": 0, "id": "", "type": "function",
                                                      "function": {"arguments": ""}}]})
                    continuation = {"index": 0, "function": {
                        "arguments": call["function"]["arguments"][len(call["function"]["arguments"])//2:] if scenario != "bad_args" else "",
                    }}
                    if scenario == "null_call_type":
                        continuation.update(id=None, type=None)
                        continuation["function"]["name"] = ""
                    await frame({"tool_calls": [continuation]})
                    for index, additional in enumerate(calls[1:], 1):
                        await frame({"tool_calls": [{"index": index, **additional}]})
                else:
                    half = len(content) // 2
                    await frame({"content": content[:half]})
                    await asyncio.sleep(0.02)
                    state["first_fragment_no_tool"] = not state["tool_calls"] if first else state["first_fragment_no_tool"]
                    if scenario == "broken_stream":
                        return
                    if scenario == "cancel":
                        await reader.read()
                        state["cancel_response_closed"] = True
                        return
                    await frame({"content": content[half:]})
                await frame({}, finish)
                if scenario == "duplicate_usage" or scenario.startswith("turn_metrics_"):
                    value = {"choices": [], "usage": usage}
                    writer.write(("data: " + json.dumps(value) + "\n\n").encode())
                writer.write(b"data: [DONE]\n\n")
                await writer.drain()
            else:
                payload = json.dumps({"id": "fixture-response", "object": "chat.completion", "model": body["model"],
                    "choices": [{"index": 0, "message": {"role": "assistant", "content": content,
                                                          "tool_calls": calls}, "finish_reason": finish}]}).encode()
                writer.write(b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: "
                             + str(len(payload)).encode() + b"\r\nConnection: close\r\n\r\n" + payload)
                await writer.drain()
        except Exception as exc:
            state["server_errors"].append(type(exc).__name__)
        finally:
            writer.close()
            await writer.wait_closed()

    server = await asyncio.start_server(handle, "127.0.0.1", 0)
    async with server:
        yield f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}", state
