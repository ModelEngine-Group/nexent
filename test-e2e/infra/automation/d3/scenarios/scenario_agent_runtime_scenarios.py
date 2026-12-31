# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""D3 real Agent SSE, tool, planning, nesting, metadata and attachment scenarios."""

from __future__ import annotations
from shared.resource_ids import absent_numeric_id

import asyncio
import json
import os
from pathlib import Path
import re
import time
from uuid import uuid4
import pytest

from d3.assets import asset_path, temporary_conversation, get_test_asset
from shared.cases import case_params
from shared.http import MODEL_TIMEOUT, assert_status, client
from shared.sse import assert_terminal_event, read_sse
from shared.runtime_fault import owned_failure_model, fault_control
from shared.auth import sign_in
from shared.case_evidence import read_sse_with_evidence, write_case_evidence
from shared.final_answers import final_answer_text
from shared.factories.conversation import owned_conversation
from shared.stop_observation import StopObservation, owned_history


RUNTIME_CASES = ['AGT-013', 'AGT-014', 'AGT-015', 'AGT-016', 'AGT-017', 'AGT-018', 'AGT-019', 'AGT-020', 'AGT-021', 'AGT-022', 'AGT-023', 'AGT-024', 'AGT-025', 'AGT-026', 'AGT-027', 'AGT-029', 'AGT-030', 'AGT-031', 'AGT-032', 'AGT-033', 'AGT-034', 'AGT-035', 'AGT-036', 'AGT-037', 'AGT-038', 'AGT-039']


def _agent_asset(key: str) -> int:
    value = get_test_asset("agents", key)
    return int(value)


def _event_text(events: list[dict]) -> str:
    return json.dumps(events, ensure_ascii=False).lower()


async def _run(identity, agent_id: int, query: str, *, conversation_id: int | None = None,
               resume: bool = False, expected: int | tuple[int, ...] = 200,
               evidence_name: str | None = None, **overrides) -> list[dict]:
    payload = {
        "query": query,
        "agent_id": agent_id,
        "conversation_id": conversation_id,
        "history": [],
        "is_debug": True,
        **overrides,
    }
    async with client("runtime", token=identity.access_token, timeout=MODEL_TIMEOUT) as api:
        async with api.stream("POST", "/agent/run", params={"resume": resume}, json=payload) as response:
            if response.status_code != 200:
                await response.aread()
            assert_status(response, expected)
            if expected != 200:
                return []
            events = (await read_sse_with_evidence(response, evidence_name, limit=2000)
                      if evidence_name else await read_sse(response, limit=2000))
    return events


async def _disconnect_persisted_run(identity, agent_id: int, conversation_id: int) -> int:
    """Start a persisted run and close the client after observable SSE data.

    Resume is a reconnection contract for an in-flight persisted conversation;
    a completed debug run has neither persisted message units nor a live stream
    to resume.
    """
    payload = {
        "query": "Return the exact marker RESUME-42 after completing the request.",
        "agent_id": agent_id,
        "conversation_id": conversation_id,
        "history": [],
        "is_debug": False,
    }
    observed = 0
    async with client("runtime", token=identity.access_token, timeout=MODEL_TIMEOUT) as api:
        async with api.stream("POST", "/agent/run", params={"resume": False}, json=payload) as response:
            assert_status(response, 200)
            async for raw in response.aiter_lines():
                line = raw.rstrip("\r")
                if not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
                    break
                observed += 1
                if observed >= 2:
                    break
    assert observed, "initial persisted run produced no SSE data before disconnect"
    return observed


async def _basic_stream(identity, mode: str) -> None:
    if mode == "core":
        events = await _run(identity, _agent_asset("basic_id"), "Reply with the exact marker D3_BASIC_OK.")
        assert_terminal_event(events)
        assert "d3_basic_ok" in _event_text(events)
    elif mode == "boundary":
        missing_agent_id = absent_numeric_id(__name__)
        async with client("runtime", token=identity.access_token) as api:
            for _ in range(2):
                response = await api.post("/agent/run", json={
                    "query": "test", "agent_id": missing_agent_id, "history": [], "is_debug": True,
                })
                assert_status(response, 404)
                assert response.json()["code"] == "NOT_FOUND"
                assert "conversation_id" not in response.headers
    else:
        owner = await sign_in('tenant_a_admin')
        assert owner.tenant_id == identity.tenant_id, 'Fault model owner and runtime user must share the declared tenant'
        async with owned_failure_model(owner, 'AGT-015') as (model_id, nonce):
            events = await _run(
                identity, _agent_asset("basic_id"), "Provider failure probe",
                model_id=model_id,
            )
            receipt = await fault_control(nonce)
            assert receipt['calls'] >= 1, 'Runtime did not reach the selected failure provider'
            payloads = [event.get('data') for event in events if isinstance(event.get('data'), dict)]
            assert payloads and payloads[-1].get('type') == 'error', 'Provider failure has no explicit root error terminal'
            assert_terminal_event(events, allow_error=True)


async def _resume(identity, valid: bool) -> None:
    async with temporary_conversation(identity, "D3 resume") as conversation_id:
        if valid:
            agent_id = _agent_asset("basic_id")
            await _disconnect_persisted_run(identity, agent_id, conversation_id)
            payload = {
                "query": "",
                "agent_id": agent_id,
                "conversation_id": conversation_id,
                "history": [],
                "is_debug": False,
            }
            async with client("runtime", token=identity.access_token, timeout=MODEL_TIMEOUT) as api:
                async with api.stream(
                    "POST", "/agent/run", params={"resume": True}, json=payload,
                ) as response:
                    assert_status(response, 200)
                    content_type = response.headers.get("content-type", "").lower()
                    if "text/event-stream" in content_type:
                        resumed = await read_sse(response, limit=2000, include_ids=True)
                        assert_terminal_event(resumed)
                        text = _event_text(resumed)
                        assert response.headers.get("X-Stream-Status") == "resumed", "Missing resume acknowledgement"
                        run_id = response.headers.get("X-AgentOS-Run-ID")
                        event_ids = [event["id"].rsplit(":", 1) for event in resumed if event.get("id")]
                        assert run_id and event_ids, "Resumed stream has no run or event identity"
                        assert all(owner == run_id for owner, _ in event_ids), "Resumed events belong to another run"
                        indices = [int(index) for _, index in event_ids]
                        assert indices == sorted(set(indices)), "Resume cursors must increase without duplicates"
                        assert "resume-42" in text
                    else:
                        body = json.loads((await response.aread()).decode("utf-8"))
                        assert str(body.get("status", "")).lower() in {"completed", "stopped"}, body
                history = await api.get(f"/conversation/{conversation_id}")
                assert_status(history, 200)
                messages = owned_history(history.json(), conversation_id)["message"]
                assert [message["role"] for message in messages] == ["user", "assistant"]
                assert [message["message_index"] for message in messages] == [0, 1]
                assistant = messages[1]
                assert "resume-42" in json.dumps(assistant, ensure_ascii=False).lower()
                units = assistant["message"]
                positions = [unit["unit_index"] for unit in units if type(unit.get("unit_index")) is int]
                assert positions and positions == sorted(set(positions)), "Duplicated or reordered saved units"
                tool_calls = [unit["tool_call_id"] for unit in units
                              if unit.get("type") in {"tool", "tool-call"} and unit.get("tool_call_id")]
                assert len(tool_calls) == len(set(tool_calls)), "Resume persisted a tool call twice"
        else:
            await _run(
                identity,
                _agent_asset("basic_id"),
                "invalid resume",
                conversation_id=absent_numeric_id(__name__),
                resume=True,
                expected=(403, 404),
                is_debug=False,
            )


async def _stop_stream_then_stop(
    identity, *, payload: dict, stop_target: str | None,
    before_stop=None, stop_when=None,
) -> tuple[list[dict], dict, dict]:
    """Consume a live /agent/run stream, stop the run mid-flight, drain.

    Returns the observed events, the first stop response body, and the run
    response headers. The stream must terminate after stop; a hung run raises
    a contract failure.
    """
    events: list[dict] = []
    first_stop: dict | None = None
    async with client("runtime", token=identity.access_token, timeout=MODEL_TIMEOUT) as api:
        async with api.stream("POST", "/agent/run", params={"resume": False}, json=payload) as response:
            assert_status(response, 200)
            headers = dict(response.headers)
            if stop_target is None:
                run_header = headers.get("run_id")
                assert run_header and str(run_header).startswith("debug-"), (
                    f"debug runs must expose a transient run_id header, got {run_header!r}"
                )
                assert "conversation_id" not in headers, (
                    "debug runs must not bind a conversation"
                )
                stop_target = str(run_header)
            try:
                async with asyncio.timeout(240):
                    async for raw in response.aiter_lines():
                        line = raw.rstrip("\r")
                        if not line.startswith("data:"):
                            continue
                        data = line[5:].strip()
                        if data == "[DONE]":
                            break
                        try:
                            parsed = json.loads(data)
                        except json.JSONDecodeError:
                            parsed = {"type": "raw", "content": data}
                        events.append(parsed if isinstance(parsed, dict) else {"type": "raw", "content": parsed})
                        if first_stop is None and (stop_when(events) if stop_when else len(events) >= 3):
                            if before_stop is not None:
                                await before_stop(stop_target)
                            async with client("runtime", token=identity.access_token) as stopper:
                                stop_response = await stopper.get(f"/agent/stop/{stop_target}")
                            assert_status(stop_response, 200)
                            first_stop = stop_response.json()
            except BaseException as exc:
                # Closing a persisted SSE subscriber need not stop its producer.
                # On observation/transport failure, cancel only this owned target.
                try:
                    async with client("runtime", token=identity.access_token) as stopper:
                        cleanup = await stopper.get(f"/agent/stop/{stop_target}")
                    assert_status(cleanup, 200)
                except Exception as cleanup_error:
                    exc.add_note(f"Owned stop cleanup failed: {type(cleanup_error).__name__}")
                if isinstance(exc, TimeoutError):
                    raise AssertionError(
                        "agent run stream did not converge within 240s after /agent/stop"
                    ) from exc
                raise
    assert first_stop is not None, "run ended before the configured stop condition was observed"
    return events, first_stop, headers


async def _stop(identity, valid: bool) -> None:
    if not valid:
        async with client("runtime", token=identity.access_token) as api:
            missing = await api.get(f"/agent/stop/{absent_numeric_id(__name__)}")
        assert_status(missing, 200)
        body = missing.json()
        assert body.get("status") == "success"
        assert body.get("already_stopped") is True
        assert "no running" in str(body.get("message", "")).lower()
        return

    agent_id = _agent_asset("parallel_id")
    slow_query = "Run the two configured delayed children concurrently and aggregate both markers."

    # 1. Normal runs stop by conversation_id and release the run slot.
    async with temporary_conversation(identity, "D3 stop live") as conversation_id:
        events, first_stop, _headers = await _stop_stream_then_stop(
            identity,
            payload={
                "query": slow_query, "agent_id": agent_id, "conversation_id": conversation_id,
                "history": [], "is_debug": False,
            },
            stop_target=str(conversation_id),
        )
        assert events, "stopped run emitted no SSE events"
        assert first_stop.get("status") == "success"
        assert "successfully stopped" in str(first_stop.get("message", "")), (
            f"stop of an active run must report success, got {first_stop}"
        )
        assert first_stop.get("already_stopped") is not True
        async with client("runtime", token=identity.access_token) as api:
            second = await api.get(f"/agent/stop/{conversation_id}")
        assert_status(second, 200)
        assert second.json().get("status") == "success"
        assert second.json().get("already_stopped") is True, (
            f"repeat stop must be idempotent, got {second.json()}"
        )

    # 2. Debug runs stop by the transient run_id header and persist nothing.
    async with client("runtime", token=identity.access_token) as api:
        before = await api.get("/conversation/list", params={
            "today_start_ms": 0, "week_start_ms": 0, "offset": 0, "limit": 100,
        })
    assert_status(before, 200)
    before_total = int((before.json().get("data") or {}).get("total") or 0)

    debug_payload = {
        "query": slow_query, "agent_id": agent_id, "conversation_id": None,
        "history": [], "is_debug": True,
    }
    events, first_stop, headers = await _stop_stream_then_stop(
        identity, payload=debug_payload, stop_target=None,
    )
    debug_run_id = str(headers["run_id"])
    assert events and first_stop.get("status") == "success"
    async with client("runtime", token=identity.access_token) as api:
        repeated = await api.get(f"/agent/stop/{debug_run_id}")
        after = await api.get("/conversation/list", params={
            "today_start_ms": 0, "week_start_ms": 0, "offset": 0, "limit": 100,
        })
    assert_status(repeated, 200)
    assert repeated.json().get("already_stopped") is True
    assert_status(after, 200)
    after_total = int((after.json().get("data") or {}).get("total") or 0)
    assert after_total == before_total, (
        f"debug run must not persist conversation records ({before_total} -> {after_total})"
    )


PROTOCOL_TAG_PATTERN = re.compile(r"Calling tools:|Observation:")
STEP_MARKER_PATTERN = re.compile(r"\*\*(?:Step|step|\u6b65\u9aa4)\s*(\d+)\*\*")


def _payload_chunks(events: list[dict], types: tuple[str, ...]) -> list[dict]:
    return [
        item for item in events
        if isinstance(item.get("data"), dict) and str(item["data"].get("type", "")) in types
    ]


async def _tool_loop(identity, mode: str) -> None:
    agent_id = _agent_asset("tool_id")
    queries = {
        "core": "Use the deterministic test tool to add 19 and 23, then answer only the result.",
        "boundary": "Call the deterministic test tool with malformed argument unknown_field=true.",
        "failure": "Call the deterministic test tool in forced-timeout mode and report the failure safely.",
    }
    events = await _run(identity, agent_id, queries[mode])
    text = _event_text(events)
    assert_terminal_event(events)
    if mode != "core":
        assert any(word in text for word in ("error", "failed", "timeout", "invalid"))
        return

    assert "42" in text and ("observation" in text or "tool" in text)

    # Assertion 6 (neutral action projection): ReAct protocol tags must never
    # resurface in model-facing step content or the final answer.
    model_side = _payload_chunks(events, ("model_output_thinking", "model_output_deep_thinking", "model_output_code", "final_answer"))
    assert model_side, "core run produced no model output events"
    for chunk in model_side:
        assert not PROTOCOL_TAG_PATTERN.search(json.dumps(chunk["data"], ensure_ascii=False)), (
            "ReAct protocol tag leaked into model-visible step content (neutral action projection broken)"
        )

    # Assertion 6 (observer contract): every tool event carries arguments
    # mapped onto declared input names, never raw positional argN keys.
    tool_events = _payload_chunks(events, ("tool",))
    assert tool_events, "core ReAct run recorded no tool observer event"
    for chunk in tool_events:
        data = chunk["data"]
        assert str(data.get("tool_name") or ""), "tool event must name the invoked tool"
        arguments = data.get("tool_arguments")
        assert isinstance(arguments, dict) and arguments, (
            f"tool observer event must carry mapped arguments: {data}"
        )
        for key in arguments:
            assert isinstance(key, str) and key and not re.fullmatch(r"arg\d+", key), (
                f"positional tool arguments were not projected to declared names: {arguments}"
            )

    # Assertion 6 (transparent empty-response retry): visible step numbers
    # advance by exactly one; retries inside the model adapter leave no gap
    # and no duplicate step.
    steps: list[int] = []
    for chunk in _payload_chunks(events, ("step_count",)):
        content = str((chunk["data"] or {}).get("content", ""))
        match = STEP_MARKER_PATTERN.search(content)
        if match:
            steps.append(int(match.group(1)))
    assert steps, "run produced no step_count events to audit"
    assert steps == list(range(steps[0], steps[0] + len(steps))), (
        f"visible step numbers must be contiguous: {steps}"
    )
    assert len(steps) == len(set(steps)), f"visible steps repeated (phantom retry step): {steps}"


async def _planning(identity, mode: str) -> None:
    agent_id = _agent_asset("plan_id")
    queries = {
        "core": "Create a two-step plan: calculate 6*7 and then state the result.",
        "boundary": "Create a plan with an intentionally impossible middle step, skip it safely, and finish.",
        "failure": "Start a plan whose deterministic tool times out and expose the failed step.",
    }
    events = await _run(identity, agent_id, queries[mode], enable_plan=True)
    text = _event_text(events)
    assert_terminal_event(events)
    assert "plan" in text or "step" in text
    if mode != "core":
        assert any(word in text for word in ("skip", "fail", "error", "timeout"))


async def _nested(identity, mode: str) -> None:
    agent_id = _agent_asset("nested_id")
    queries = {
        "core": "Ask both configured child agents for their markers and combine them in order.",
        "boundary": "Ask the empty-result child and the normal child, preserving their order.",
        "failure": "Ask the failing child, then return a bounded error without inventing its result.",
    }
    events = await _run(identity, agent_id, queries[mode])
    assert_terminal_event(events, allow_error=mode == "failure")
    text = _event_text(events)
    assert "agent" in text
    if mode == "failure":
        assert "error" in text or "failed" in text


async def _parallel(identity, mode: str) -> None:
    agent_id = _agent_asset("parallel_id")
    if mode == "failure":
        await _parallel_timeout_and_cancel(identity, agent_id)
        return
    query = {
        "core": "Run the two configured delayed children concurrently and aggregate both markers.",
        "boundary": "Run one successful and one failing child concurrently and retain the successful result.",
    }[mode]
    started = time.monotonic()
    events = await _run(identity, agent_id, query)
    elapsed = time.monotonic() - started
    assert_terminal_event(events)
    text = _event_text(events)
    assert elapsed < 300
    if mode != "core":
        assert "fail" in text or "timeout" in text or "cancel" in text or "error" in text


async def _parallel_timeout_and_cancel(identity, agent_id: int) -> None:
    for attempt in (1, 2):
        nonce = uuid4().hex[:12]
        timeout_marker = f"DEPENDENCY_TIMEOUT_{nonce}"
        hold_marker = f"CANCELLATION_TARGET_{nonce}"
        query = (
            "Delegate the two independent tasks below to the two configured children concurrently. "
            "Pass the indicated Python snippets unchanged. Each child must run its snippet once and use its "
            "actual output. Do not add retries, extra waits, or other business operations.\n"
            "First child: check a controlled simulated dependency that exceeds its deadline. Run:\n"
            "from time import sleep\n"
            "from concurrent.futures import ThreadPoolExecutor, TimeoutError\n"
            "with ThreadPoolExecutor(max_workers=1) as pool:\n"
            "    try:\n"
            "        pool.submit(sleep, 0.5).result(timeout=0.05)\n"
            "    except TimeoutError:\n"
            f"        print('{timeout_marker}')\n"
            "Report the deadline exception from the tool output.\n"
            "Second child: run the one bounded hold below. The test runner will stop the owning run while this is active. Run:\n"
            "from time import sleep\n"
            f"print('{hold_marker}', flush=True)\n"
            "sleep(30)\n"
        )
        observed = {}

        def stop_when(events):
            event = events[-1]
            invocation = event.get("invocation_id")
            if not invocation:
                return False
            kind = event.get("type")
            if kind == "subagent_start":
                observed.setdefault(invocation, {})["started"] = len(events)
            elif kind == "subagent_end":
                observed.setdefault(invocation, {})["ended"] = len(events)
            elif kind == "execution_logs" and timeout_marker in str(event.get("content", "")):
                observed.setdefault(invocation, {})["timeout"] = True
            elif kind == "tool" and hold_marker in str(event.get("tool_arguments", "")):
                observed.setdefault(invocation, {})["holding"] = True
            return any(
                timed.get("timeout") and held.get("holding") and not held.get("ended")
                and held.get("started", len(events) + 1) < timed.get("ended", len(events) + 1)
                for timed_id, timed in observed.items()
                for held_id, held in observed.items()
                if timed_id != held_id
            )

        events, stop, headers = await _stop_stream_then_stop(identity, stop_target=None, stop_when=stop_when, payload={
            "query": query, "agent_id": agent_id, "history": [], "is_debug": True,
        })
        assert stop.get("status") == "success" and stop.get("already_stopped") is not True
        assert not any(event.get("type") == "final_answer" and not event.get("invocation_id")
                       and event.get("content") for event in events), "Cancelled parent returned an answer"
        run_id = headers["run_id"]
        observer = StopObservation(identity, f"AGT-031-{attempt}")
        try:
            await observer.wait_stopped(run_id)
        finally:
            observer.close()
        async with client("runtime", token=identity.access_token) as api:
            repeated = await api.get(f"/agent/stop/{run_id}")
        assert_status(repeated, 200)
        assert repeated.json().get("already_stopped") is True
        write_case_evidence(f"AGT-031-timeout-stop-{attempt}", {"run_id": run_id, "children": observed,
            "stop": stop, "repeat": repeated.json()}, secrets=(identity.access_token, identity.refresh_token))


async def _metadata(identity, mode: str) -> None:
    marker = "D3-META-314159"
    metadata = {"project": marker, "nested": {"scope": "runtime"}}
    if mode == "core":
        agent_id = _agent_asset("metadata_id")
        owner = await sign_in('tenant_a_dev')
        async with client('config', token=owner.access_token) as api:
            published = await api.post(f'/agent/{agent_id}/publish', json={'version_name': 'metadata-isolation'})
            assert_status(published, 200)
        async with owned_conversation(identity, 'Runtime metadata isolation') as conversation_id:
            events = await _run(
                identity, agent_id, "Return the runtime metadata project marker.",
                conversation_id=conversation_id, metadata=metadata,
                is_debug=False, version_no=published.json()['version_no'],
                evidence_name='AGT-032-metadata-stream',
            )
            answer = final_answer_text(events)
            assert marker.lower() in answer.lower(), 'Completed root answer omitted the metadata marker'
            async with client('runtime', token=identity.access_token) as api:
                response = await api.get(f'/conversation/{conversation_id}')
                assert_status(response, 200)
            rows = response.json()['data']
            assert len(rows) == 1, 'Owned conversation history is missing or ambiguous'
            persisted = rows[0]
            write_case_evidence('AGT-032-metadata-isolation', {
                'answer': answer, 'runtime_metadata': persisted.get('runtime_metadata'),
                'runtime_metadata_version': persisted.get('runtime_metadata_version'),
                'meta_data': persisted.get('meta_data'),
            })
            assert persisted.get('runtime_metadata') == metadata
            assert persisted.get('runtime_metadata_version', 0) >= 1
            assert marker not in json.dumps(persisted.get('meta_data'), ensure_ascii=False)
    elif mode == "boundary":
        await _run(
            identity, _agent_asset("metadata_id"), "Do not confuse audit fields with runtime metadata.",
            metadata=metadata, context_policy={"unknown": True}, expected=422,
        )
    else:
        oversized = {"value": "x" * 2000000}
        await _run(identity, _agent_asset("metadata_id"), "oversized metadata", metadata=oversized, expected=413)


async def _tool_params(identity, valid: bool) -> None:
    agent_id = _agent_asset("tool_id")
    if valid:
        service_name = str(get_test_asset("mcp", "service_name"))
        async with client("config", token=identity.access_token) as api:
            agent = await api.post('/agent/search_info', json={'agent_id': agent_id, 'version_no': 0})
            assert_status(agent, 200)
            agent_row = agent.json().get('data') or agent.json()
            agent_name = str(agent_row['name'])
            listed = await api.get("/tool/list")
            assert_status(listed, 200)
            tools = [tool for tool in listed.json()
                     if tool.get("usage") == service_name
                     and tool.get("origin_name") == "deterministic_add"]
            assert len(tools) == 1, "expected the exact owned deterministic tool"
            tool = tools[0]
            configured = await api.post("/tool/update", json={
                "tool_id": int(tool.get("tool_id") or tool["id"]),
                "agent_id": agent_id, "version_no": 0, "enabled": True,
                "params": {"left": 1, "right": 2},
            })
            assert_status(configured, 200)
        wire = Path(os.environ["NEXENT_TEST_MCP_WIRE_LOG"])
        offset = wire.stat().st_size if wire.exists() else 0
        params = {"agents": {agent_name: {"tools": {tool["name"]: {"left": 40, "right": 2}}}}}
        events = await _run(identity, agent_id, "Call the configured addition tool with left=1 and right=2, then return its result.", tool_params=params)
        assert_terminal_event(events)
        with wire.open("rb") as handle:
            handle.seek(offset)
            calls = [json.loads(line) for line in handle if line.strip()]
        additions = [call for call in calls if call.get("tool") == "deterministic_add"]
        assert additions, "the owned MCP tool was not invoked"
        assert all(call["arguments"] == {"left": 40, "right": 2} and call["result"] == 42
                   for call in additions), "request overrides did not reach the actual tool invocation"
        assert "42" in _event_text(events)
        wire_size = wire.stat().st_size
        unknown = {"agents": {agent_name: {"tools": {tool["name"]: {"unknown_param": 1}}}}}
        await _run(identity, agent_id, "Probe an unknown tool parameter.", expected=400, tool_params=unknown)
        assert wire.stat().st_size == wire_size, "an unknown override must not call the MCP provider"
    else:
        params = {"agents": {"d3_tool_agent": {"tools": {"deterministic_test_tool": {"unknown_param": 1}}}}}
        events = await _run(identity, agent_id, "Reply UNKNOWN_MAPPING_IGNORED.", tool_params=params)
        assert_terminal_event(events)
        assert "unknown_mapping_ignored" in _event_text(events)


async def _upload_attachment(identity) -> tuple[dict, str]:
    source = asset_path("files", "small_text")
    async with client("runtime", token=identity.access_token) as api:
        response = await api.post(
            "/file/storage", files={"files": (source.name, source.read_bytes(), "text/plain")},
            data={"folder": "attachments"},
        )
    assert_status(response, 200)
    record = response.json()["results"][0]
    assert record.get("success") is True, f"attachment upload failed: {record}"
    object_name = record.get("object_name") or record.get("key")
    assert object_name, f"attachment upload omitted object name: {record}"
    return record, object_name


async def _attachments(identity, mode: str) -> None:
    if mode == "boundary":
        events = await _run(
            identity, _agent_asset("basic_id"), "Read missing attachment.",
            minio_files=[{"object_name": "attachments/missing.txt", "filename": "missing.txt"}],
        )
        assert "error" in _event_text(events) or "missing" in _event_text(events)
        return
    record, object_name = await _upload_attachment(identity)
    try:
        files = [record, record] if mode == "core" else [record, {**record, "object_name": "missing"}]
        events = await _run(
            identity, _agent_asset("attachment_id"),
            "Read the attachments and return their D3 marker without inventing missing content.",
            minio_files=files,
        )
        if mode == "core":
            assert_terminal_event(events)
            assert "d3" in _event_text(events)
        else:
            assert "missing" in _event_text(events) or "error" in _event_text(events), events
    finally:
        if object_name:
            async with client("config", token=identity.access_token) as api:
                cleanup = await api.delete(f"/file/storage/{object_name}")
            assert_status(cleanup, 200)


@pytest.mark.asyncio
async def execute_agent_runtime_scenario(case: dict, identity) -> None:
    case_id = case["id"]
    handlers = {
        "AGT-013": lambda: _basic_stream(identity, "core"),
        "AGT-014": lambda: _basic_stream(identity, "boundary"),
        "AGT-015": lambda: _basic_stream(identity, "failure"),
        "AGT-016": lambda: _resume(identity, True),
        "AGT-017": lambda: _resume(identity, False),
        "AGT-018": lambda: _stop(identity, True),
        "AGT-019": lambda: _stop(identity, False),
        "AGT-020": lambda: _tool_loop(identity, "core"),
        "AGT-021": lambda: _tool_loop(identity, "boundary"),
        "AGT-022": lambda: _tool_loop(identity, "failure"),
        "AGT-023": lambda: _planning(identity, "core"),
        "AGT-024": lambda: _planning(identity, "boundary"),
        "AGT-025": lambda: _planning(identity, "failure"),
        "AGT-026": lambda: _nested(identity, "core"),
        "AGT-027": lambda: _nested(identity, "boundary"),
        "AGT-029": lambda: _parallel(identity, "core"),
        "AGT-030": lambda: _parallel(identity, "boundary"),
        "AGT-031": lambda: _parallel(identity, "failure"),
        "AGT-032": lambda: _metadata(identity, "core"),
        "AGT-033": lambda: _metadata(identity, "boundary"),
        "AGT-034": lambda: _metadata(identity, "failure"),
        "AGT-035": lambda: _tool_params(identity, True),
        "AGT-036": lambda: _tool_params(identity, False),
        "AGT-037": lambda: _attachments(identity, "core"),
        "AGT-038": lambda: _attachments(identity, "boundary"),
        "AGT-039": lambda: _attachments(identity, "failure"),
    }
    await handlers[case_id]()
