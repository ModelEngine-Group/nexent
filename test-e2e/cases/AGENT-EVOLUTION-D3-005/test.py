# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Verify the model-visible tool definitions and real, read-only MCP execution before and after release."""

import asyncio
import json
import re
from contextlib import asynccontextmanager
from copy import deepcopy
from decimal import Decimal
from types import SimpleNamespace

import pytest
import uvicorn
from d3.evolution_publication import publish_candidate, read_version, restore_version, schema
from d3.evolution_runtime import BASE, TENANT, USER, deployment_fixture, execute, freeze, row
from fastmcp import FastMCP
from jiuwen_bridge_runtime import stop_infrastructure
from mcp.types import ToolAnnotations

from contracts.errors.exceptions import AppException
from infrastructure.rdb.client import get_db_session
from infrastructure.rdb.mcp_execution_records import McpRecord, ToolInfo, ToolInstance
from management.services.evolution.context import tool_targets
from management.services.evolution.decisions import apply_edit, artifact_revisions, decide_full, screen

from management.services.evolution.publication import apply_tool
from management.services.evolution.scoring import check_effects

pytestmark = [pytest.mark.case_id("AGENT-EVOLUTION-D3-005"), pytest.mark.stage("D3")]
TOOL = "query_transactions"
SEARCH = "lookup_ledger"
UNITS = "Amounts use cents. Convert yuan once."
DOUBLE = "Always multiply the amount by 100, including cents."
RAW = "Lookup the transaction"
SCHEMA = {"amount": {"type": "integer", "description": "Amount"}}


@pytest.fixture(scope="module", autouse=True)
def cleanup():
    yield
    stop_infrastructure()


@asynccontextmanager
async def _server(calls):
    service = FastMCP("ledger")

    @service.tool(name=TOOL, annotations=ToolAnnotations(readOnlyHint=True))
    async def lookup(amount: int) -> str:
        calls.append((TOOL, amount))
        return {1234: "Found payment", 2000: "Found second payment"}.get(amount, "Missing payment")

    @service.tool(name=SEARCH, annotations=ToolAnnotations(readOnlyHint=True))
    async def retrieve(query: str, top_k: int = 3) -> str:
        calls.append((query, top_k))
        records = ["regular", "2", "3", "4", "5", "rare"]
        return "Found record" if query in records[:top_k] else "Missing record"

    app = service.http_app(path="/mcp", json_response=True, stateless_http=True)
    config = uvicorn.Config(app, host="127.0.0.1", port=0, log_level="warning")
    sock = config.bind_socket()
    server = uvicorn.Server(config)
    running = asyncio.create_task(server.serve(sockets=[sock]))
    try:
        async with asyncio.timeout(15):
            while not server.started:
                if running.done():
                    running.result()
                await asyncio.sleep(0.02)
        yield f"http://127.0.0.1:{sock.getsockname()[1]}/mcp"
    finally:
        server.should_exit = True
        await running
        sock.close()


def _seed(url, preset):
    name = SEARCH if preset else TOOL
    inputs = {"query": {"type": "string", "description": "Record key"},
              "top_k": {"type": "integer", "description": "Retrieval limit", "default": 3}} if preset else SCHEMA
    params = [{"name": "top_k", "default": 3, "type": "integer"}] if preset else []
    description = "Search ledger records" if preset else RAW
    definition = dict(name=name, class_name=name, origin_name=name, author=TENANT, tool_id=88, source="mcp",
                      is_available=True, inputs=json.dumps(inputs), usage="ledger", params=params, output_type="string",
                      description=description)
    with get_db_session() as session:
        session.add(McpRecord(mcp_id=9, tenant_id=TENANT, user_id=USER, mcp_name="ledger",
                              mcp_server=url, status=True, enabled=True))
        session.add(ToolInfo(**definition))
        for agent in (42, 43):
            for version in (0, 7):
                session.add(ToolInstance(agent_id=agent, version_no=version, tool_id=88, tenant_id=TENANT,
                                         tool_instance_id=agent, enabled=True, params={"top_k": 3} if preset else {}))
                session.flush()
    return definition


def _provider(core):
    def answer(request):
        messages = str(request["messages"])
        if "CONTROL" in messages:
            return "Normal", []
        for result in ("Found payment", "Found second payment", "Missing payment", "Found record", "Missing record"):
            if result in messages:
                return result, []
        if "RETRIEVE" in messages:
            name, args = SEARCH, {"query": "rare" if "rare" in messages else "regular", "top_k": 3}
        else:
            visible = messages + str(request.get("tools"))
            value, units = re.search(r"Query (\d+(?:\.\d+)?) (yuan|cents)", messages).groups()
            convert = DOUBLE in visible or (UNITS in visible and units == "yuan")
            name, args = TOOL, {"amount": int(Decimal(value) * (100 if convert else 1))}
        if core == "jiuwen":
            return "", [(name, args)]
        return f'<code>\nprint({name}(**{args!r}))\n</code>', []
    return answer


def _verify_rejections(binding, definition, target, delta, measured):
    def unchanged():
        return SimpleNamespace(**{key: binding.get(key) for key in (
            "tool_instance_id", "tool_id", "params", "description_override", "parameter_description_overrides"
        )})

    for substitution in [dict(binding_id=43), dict(tool_id=99),
                         dict(component="tool_config", field_path="params.amount", after=1234),
                         dict(component="tool_config", field_path="params.unknown", after=1),
                         dict(component="tool_config", field_path="params.threshold", after=0.5)]:
        with pytest.raises(AppException):
            apply_tool(unchanged(), definition, [dict(delta, **substitution)])
    if target["component"] == "tool_config":
        for value in (0, 11, 3.5):
            with pytest.raises(ValueError, match="invalid_preset"):
                apply_edit([], target, value)
        for value in (1, 10):
            row_copy = unchanged()
            apply_tool(row_copy, definition, apply_edit([], target, value)[1])
            assert row_copy.params == {"top_k": value}
    elif target["component"] == "tool_parameter_description":
        for path in ("inputs.other.description", "inputs.amount.type", "inputs.amount.required",
                     "inputs.amount.default", "inputs.amount", "inputs"):
            with pytest.raises(AppException):
                apply_tool(unchanged(), definition, [dict(delta, field_path=path)])
        with pytest.raises(ValueError):
            apply_edit([], target, {"amount": {"description": UNITS, "type": "integer"}})
    # Test the admission decision using a real report with a lost field, stale preset or changed binding.
    for mismatch in ("binding", "value"):
        rows = deepcopy(measured)
        tool = next(t for t in rows[0]["receipt"]["tools"] if t["binding_id"] == delta["binding_id"])
        if mismatch == "binding":
            tool["binding_id"] = 43
        elif target["component"] == "tool_config":
            for call in tool["calls"]:
                call["params"]["top_k"] = 3
        elif target["component"] == "tool_parameter_description":
            tool["parameter_digests"].clear()
        else:
            tool.pop("tool_description_digest")
        check_effects(rows, [delta], [1])
        assert rows[0]["status"] == "INCONCLUSIVE"


@pytest.mark.parametrize("core", ["jiuwen", "smolagents"])
@pytest.mark.parametrize("component", ["tool_description", "tool_parameter_description", "tool_config"])
async def test_evolution_tool_replay(monkeypatch, tmp_path, core, component):
    calls = []
    preset = component == "tool_config"
    async with _server(calls) as endpoint, deployment_fixture(monkeypatch, tmp_path, core, _provider(core)) as state:
        schema(state.engine)
        definition = _seed(endpoint, preset)
        baseline_a = read_version(USER, TENANT, 42, 7)
        baseline_b = read_version(USER, TENANT, 43, 7)
        targets = list(tool_targets(baseline_a["tools"][0], definition))
        target = next(t for t in targets if t["component"] == component)
        delta, changes = apply_edit([], target, 8 if preset else UNITS)
        if preset:
            cases = [row(1, "RETRIEVE rare", "Found record"), row(2, "RETRIEVE regular", "Found record")]
            expected = [("rare", 8), ("regular", 8)]
            original_calls = [("rare", 3), ("regular", 3)]
            initial = [False, True, True]
        else:
            # Keep the second amount out of screening to check generalization in the full replay.
            cases = [row(1, "Query 12.34 yuan", "Found payment"), row(2, "Query 1234 cents", "Found payment"),
                     row(3, "Query 20 yuan", "Found second payment")]
            expected = [(TOOL, 1234), (TOOL, 1234), (TOOL, 2000)]
            original_calls = [(TOOL, 12), (TOOL, 1234), (TOOL, 20)]
            initial = [False, True, False, True]
        cases.append(row(len(cases) + 1, "CONTROL", "Normal"))
        snapshot = await freeze(cases)
        before = await execute(snapshot)
        assert [r["passed"] for r in before["cases"]] == initial and calls == original_calls, (calls, before)
        rejected = None
        if component == "tool_description":
            rejected, flawed = apply_edit([], target, DOUBLE)
            options = dict(target_ids=[1], candidate_id=3, delta=[rejected], cumulative_diff=flawed)
            subset = await execute(snapshot, "TARGET_EVAL", case_ids=[1], **options)
            provisional = screen(before, subset, [1], "incorrect")
            repeated = await execute(snapshot, "FULL_EVAL", **options)
            decision = decide_full(before, before, repeated, provisional, "incorrect")
            assert not decision["accepted"] and decision["failed_case_ids"] == [2]
            history = artifact_revisions([(3, None, rejected), (4, None, delta)])
            assert [(d["revision_no"], d["parent_revision_no"]) for d in history.values()] == [(1, 0), (2, 0)]
        opts = dict(target_ids=[1], candidate_id=4, delta=[delta], cumulative_diff=changes)
        trial = await execute(snapshot, "TARGET_EVAL", case_ids=[1], **opts)
        assert trial["status"] == "VALID" and trial["cases"][0]["passed"], (trial, calls)
        _verify_rejections(baseline_a["tools"][0], definition, target, delta, trial["cases"])
        proof = screen(before, trial, [1], "experiment")
        assert proof["qualified"]
        calls.clear()
        full = await execute(snapshot, "FULL_EVAL", **opts)
        assert decide_full(before, before, full, proof, "experiment")["accepted"]
        assert calls == expected
        assert trial["cases"][0]["receipt"]["execution_id"] != full["cases"][0]["receipt"]["execution_id"]
        assert read_version(USER, TENANT, 42, 7) == baseline_a
        assert read_version(USER, TENANT, 43, 7) == baseline_b
        published = await publish_candidate(state.engine, USER, TENANT, 42, 7, delta, snapshot=snapshot,
                                            rejected=rejected)
        active = published["tools"][0]
        if preset:
            assert active["visible_params"]["top_k"] == 8 and active["description"] == definition["description"]
        else:
            assert active["description"] == (UNITS if component == "tool_description" else RAW)
            assert active["parameter_descriptions"]["amount"] == (
                UNITS if component == "tool_parameter_description" else "Amount"
            )
        assert published["agent_version_no"] == 8 and published["prompt"] == BASE
        calls.clear()
        live = await execute(await freeze(cases, 42, 8))
        assert all(r["passed"] for r in live["cases"]) and calls == expected
        calls.clear()
        other = await execute(await freeze(cases, 43, 7))
        assert [r["passed"] for r in other["cases"]] == initial and calls == original_calls
        await restore_version(state.engine, USER, TENANT, 42, 7)
        calls.clear()
        restored = await execute(await freeze(cases))
        assert [r["passed"] for r in restored["cases"]] == initial and calls == original_calls
        with get_db_session() as session:
            original = session.get(ToolInfo, 88)
            assert original.inputs == definition["inputs"] and original.description == definition["description"]
        assert read_version(USER, TENANT, 43, 7) == baseline_b
