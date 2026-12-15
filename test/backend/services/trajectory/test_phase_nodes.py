# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Only explicit lifecycle phases survive technical-span filtering."""

import pytest

from ops.services.trajectory.nodes import build_nodes
from test.backend.services.trajectory.test_nodes import request, span


def test_lifecycle_phase_keeps_parent_and_does_not_inflate_tool_or_model_counts():
    phase = span(
        "prepare",
        "root",
        "CHAIN",
        **{
            "nexent.node.kind": "phase",
            "input.value": "input",
            "output.value": "output",
        },
    )
    nodes, _, coverage = build_nodes(
        request(
            span("root"),
            phase,
            span("noise", "prepare", "CHAIN"),
            span("memory", "prepare", "CHAIN", **{"nexent.node.kind": "phase"}),
            span(
                "model",
                "noise",
                "LLM",
                **{"llm.token_count.prompt": "2", "llm.token_count.completion": "3"},
            ),
        ),
        conversation_id="123",
    )
    indexed = {n["id"]: n for n in nodes}
    assert "prepare" in indexed and "memory" in indexed and "noise" not in indexed
    assert (
        indexed["prepare"]["kind"] == "phase"
        and indexed["prepare"]["parent_id"] == "root"
    )
    assert indexed["memory"]["parent_id"] == indexed["model"]["parent_id"] == "prepare"
    assert (
        indexed["prepare"]["duration_ms"] == 20 and indexed["prepare"]["usage"] is None
    )
    assert (
        indexed["root"]["model_call_count"] == 1
        and indexed["root"]["tool_call_count"] == 0
    )
    assert indexed["root"]["usage"]["total"] == 5 and coverage["complete"]


def test_existing_sandbox_warmup_is_visible_but_unknown_chain_is_hidden():
    warmup = span("warmup", "root", "CHAIN")
    warmup["name"] = "agent.sandbox.warmup"
    nodes, _, _ = build_nodes(
        request(span("root"), warmup, span("noise", "root", "CHAIN")),
        conversation_id="123",
    )
    assert [(n["id"], n["kind"]) for n in nodes] == [
        ("root", "agent"),
        ("warmup", "phase"),
    ]


def test_grouped_memory_phase_exposes_agent_name_without_changing_node_kind():
    phase = span(
        "memory", "root", "CHAIN",
        **{"nexent.node.kind": "phase", "agent.name": "子智能体", "agent.id": "2"},
    )
    phase["name"] = "memory.prepare"
    nodes, _, _ = build_nodes(request(span("root"), phase), conversation_id="123")
    memory = next(node for node in nodes if node["id"] == "memory")
    assert memory["attributes"]["agent.name"] == "子智能体"
    assert memory["kind"] == "phase" and memory["agent_version_no"] is None
    assert memory["parent_id"] == "root" and memory["usage"] is None


@pytest.mark.parametrize("display,expected", [
    (" 通用助手 ", "通用助手"), (None, "general_assistant"),
    ("   ", "general_assistant"), (7, "general_assistant"),
])
def test_agent_node_prefers_captured_display_name(display, expected):
    nodes, _, _ = build_nodes(request(
        span("root", **{"agent.name": "general_assistant", "agent.display_name": display}),
        span("tool", "root", "TOOL", **{"tool.name": "python_interpreter", "agent.display_name": "工具所属智能体"}),
    ), conversation_id="123")
    assert nodes[0]["name"] == expected
    assert nodes[1]["name"] == "python_interpreter"


@pytest.mark.parametrize("display,expected", [(None, "通用助手"), ("  ", "通用助手"), ("记忆助手", "记忆助手")])
def test_memory_name_uses_own_display_or_unique_captured_agent(display, expected):
    memory = span("memory", "root", "CHAIN", **{
        "nexent.node.kind": "phase", "agent.id": "7", "agent.name": "general_assistant",
        "agent.display_name": display,
    })
    memory["name"] = "memory.prepare"
    nodes, _, _ = build_nodes(request(memory, span("root", **{
        "agent.id": "7", "agent.name": "general_assistant", "agent.display_name": "通用助手",
    })), conversation_id="123")
    phase = next(node for node in nodes if node["id"] == "memory")
    assert phase["attributes"]["agent.display_name"] == expected
    assert phase["attributes"]["agent.name"] == "general_assistant"


def test_legacy_memory_does_not_choose_between_conflicting_captured_names():
    memory = span("memory", "root", "CHAIN", **{
        "nexent.node.kind": "phase", "agent.id": "7", "agent.name": "general_assistant",
    })
    memory["name"] = "memory.prepare"
    nodes, _, _ = build_nodes(request(span("root"), memory,
        span("one", "root", **{"agent.id": "7", "agent.display_name": "名称一"}),
        span("two", "root", **{"agent.id": "7", "agent.display_name": "名称二"}),
    ), conversation_id="123")
    phase = next(node for node in nodes if node["id"] == "memory")
    assert "agent.display_name" not in phase["attributes"]
    assert phase["attributes"]["agent.name"] == "general_assistant"


def test_legacy_memory_can_use_the_captured_subagent_node_name():
    memory = span("memory", "root", "CHAIN", **{
        "nexent.node.kind": "phase", "agent.id": "7", "agent.name": "general_agent",
    })
    memory["name"] = "memory.prepare"
    nodes, _, _ = build_nodes(request(span("root"), memory,
        span("child", "root", **{"agent.id": "7", "agent.name": "通用子智能体"}),
    ), conversation_id="123")
    phase = next(node for node in nodes if node["id"] == "memory")
    assert phase["attributes"]["agent.display_name"] == "通用子智能体"


@pytest.mark.parametrize("native", [False, True])
def test_sandbox_initialization_collapses_internal_phases_and_keeps_code(native):
    def phase(identity, parent, name):
        value = span(identity, parent, "CHAIN", **{"nexent.node.kind": "phase"})
        value["name"] = name
        if native:
            value["attributes"] = [a for a in value["attributes"] if a["key"] != "nexent.parent_record_id"]
            value["parentSpanId"] = parent.ljust(16, "0")
        return value

    nodes, _, coverage = build_nodes(request(
        span("root"), span("python", "root", "TOOL"),
        phase("init", "python", "agent.sandbox.initialize"),
        phase("warm", "init", "agent.sandbox.warmup"),
        phase("workspace", "init", "agent.sandbox.workspace"),
        phase("code", "python", "code.execute"),
        span("tool", "code", "TOOL"),
    ), conversation_id="123")
    indexed = {node["id"]: node for node in nodes}
    assert "warm" not in indexed and "workspace" not in indexed
    assert indexed["init"]["parent_id"] == indexed["code"]["parent_id"] == "python"
    assert indexed["init"]["direct_child_count"] == 0
    assert indexed["python"]["direct_child_count"] == 2
    assert indexed["init"]["duration_ms"] == 20 and indexed["code"]["duration_ms"] == 20
    assert indexed["root"]["tool_call_count"] == 2 and coverage["complete"]


def _timed(identity, kind, start, end, parent="root", **attributes):
    record = span(identity, parent, kind, **attributes)
    record.update(startTimeUnixNano=str(start * 1_000_000), endTimeUnixNano=str(end * 1_000_000))
    return record


@pytest.mark.parametrize("first_kind", ["LLM", "TOOL"])
def test_pre_call_uses_earliest_actual_call_and_groups_only_contained_setup(first_kind):
    root = _timed("root", "AGENT", 1000, 2000, None, **{"nexent.trajectory.root": True,
                  "nexent.business_status": "failed", "nexent.agent.failure_reason": "later failure"})
    setup = _timed("agent.runtime.prepare", "CHAIN", 1010, 1050, **{"nexent.node.kind": "phase"})
    late = _timed("agent.sandbox.initialize", "CHAIN", 1090, 1200, **{"nexent.node.kind": "phase"})
    first = _timed("first", first_kind, 1100, 1700, "chain", **{"llm.token_count.total": 3})
    second = _timed("second", "LLM" if first_kind == "TOOL" else "TOOL", 1500, 1550, **{"llm.token_count.total": 3})
    items = [second, late, setup, first, _timed("chain", "CHAIN", 1050, 1750), root]
    result, root_id, coverage = build_nodes(request(*items), conversation_id="123")
    indexed = {node["id"]: node for node in result}
    stage, = [node for node in result if node["name"] == "agent.before_first_call"]
    assert coverage["complete"] and stage["parent_id"] == root_id
    assert stage["display_trace_id"] == stage["id"] != indexed[root_id]["display_trace_id"]
    assert stage["started_at"] == indexed[root_id]["started_at"]
    assert stage["finished_at"] == indexed["first"]["started_at"] and stage["duration_ms"] == 100
    assert stage["status"] == "completed" and "failure_reason" not in stage
    assert "agent.runtime.prepare" not in indexed
    assert stage["attributes"]["nexent.runtime.timings_ms"] == {"build": 40, "other": 60}
    after = indexed["root:after_last_call"]
    assert after["started_at"] == indexed["first"]["finished_at"] and after["duration_ms"] == 300
    assert after["finished_at"] == indexed[root_id]["finished_at"] and after["parent_id"] == root_id
    assert after["status"] != "failed" and "failure_reason" not in after
    assert indexed["agent.sandbox.initialize"]["parent_id"] == root_id
    assert stage["direct_child_count"] == 0 and stage["usage"] is None
    assert indexed["first"]["parent_id"] == indexed["second"]["parent_id"] == root_id
    assert indexed[root_id]["usage"]["total"] == 3
    assert indexed[root_id]["tool_call_count"] == indexed[root_id]["model_call_count"] == 1
    assert indexed[root_id]["duration_ms"] == 1000
    reversed_nodes, _, _ = build_nodes(request(*reversed(items)), conversation_id="123")
    assert next(n for n in reversed_nodes if n["name"] == stage["name"])["id"] == stage["id"]


@pytest.mark.parametrize("status", ["failed", "cancelled", "completed"])
def test_pre_call_without_any_call_retains_only_early_terminal_outcomes(status):
    root = _timed("agent.run", "AGENT", 1000, 1109, None, **{
        "nexent.business_status": status, "nexent.duration_ms": 108,
        "nexent.preparation.failure_reason": "First turn preparation failed", "nexent.agent_run_id": "a" * 32,
    })
    nodes, _, _ = build_nodes(request(root), conversation_id="30")
    if status == "completed":
        assert len(nodes) == 1
        return
    agent, step = nodes
    assert step["status"] == status and step["duration_ms"] == agent["duration_ms"] == 108
    assert step["finished_at"] == agent["finished_at"]
    assert agent["direct_child_count"] == 1 and agent["tool_call_count"] == agent["model_call_count"] == 0
    if status == "failed":
        assert step["failure_reason"] == agent["failure_reason"]
        assert step["attributes"]["nexent.agent_run_id"] == "a" * 32
    else:
        assert "failure_reason" not in step


@pytest.mark.parametrize("complete, start", [(False, 1010), (True, 990), (True, 1200), (True, 0)])
def test_pre_call_never_guesses_a_missing_or_inconsistent_boundary(complete, start):
    root = _timed("agent.run", "AGENT", 1000, 1100, None)
    first = _timed("first", "LLM", start, 1060, "agent.run")
    nodes, _, _ = build_nodes(request(root, first), conversation_id="30", complete=complete)
    assert [node["name"] for node in nodes] == ["agent.run", "first"]


@pytest.mark.parametrize("run_id", ["a" * 32, "bad-id", "a" * 32 + "\n", None])
def test_worker_failure_keeps_only_valid_run_id_on_both_startup_nodes(run_id):
    root = _timed("agent.run", "AGENT", 1000, 1100, None, **{
        "nexent.business_status": "failed", "nexent.agent.failure_reason": "MCP connection timeout",
        **({"nexent.agent_run_id": run_id} if run_id is not None else {}),
    })
    nodes, _, _ = build_nodes(request(root), conversation_id="123")
    assert [node["name"] for node in nodes] == ["agent.run", "agent.before_first_call"]
    for node in nodes:
        assert node["failure_reason"] == "MCP connection timeout"
        if run_id == "a" * 32:
            assert node["attributes"]["nexent.agent_run_id"] == run_id
        else:
            assert "nexent.agent_run_id" not in node["attributes"]


@pytest.mark.parametrize("case", ["late", "incomplete", "cancelled", "child"])
def test_worker_run_id_is_scoped_to_confirmed_startup_failure(case):
    attrs = {"nexent.business_status": "cancelled" if case == "cancelled" else "failed",
             "nexent.agent.failure_reason": "worker error", "nexent.agent_run_id": "a" * 32}
    records = [_timed("agent.run", "AGENT", 1000, 1100, None, **({} if case == "child" else attrs))]
    if case == "late":
        records.append(_timed("model", "LLM", 1010, 1090, "agent.run"))
    if case == "child":
        records.append(_timed("child", "AGENT", 1010, 1090, "agent.run", **attrs))
    nodes, _, _ = build_nodes(request(*records), conversation_id="123", complete=case != "incomplete")
    assert all("nexent.agent_run_id" not in n["attributes"] and "_worker_run_id" not in n for n in nodes)


def test_pre_call_skips_wall_clock_jump_and_duplicate_phase():
    root = _timed("agent.run", "AGENT", 1000, 2000, None, **{"nexent.duration_ms": 10})
    first = _timed("first", "LLM", 1500, 1600, "agent.run")
    nodes, _, _ = build_nodes(request(root, first), conversation_id="30")
    assert len(nodes) == 2
    recorded = _timed("agent.before_first_call", "CHAIN", 1000, 1500, "agent.run", **{"nexent.node.kind": "phase"})
    root = _timed("agent.run", "AGENT", 1000, 2000, None)
    nodes, _, _ = build_nodes(request(root, recorded, first), conversation_id="30")
    assert [n["name"] for n in nodes] == ["agent.run", "agent.before_first_call", "first", "agent.after_last_call"]


def test_runtime_preparation_combines_only_first_call_work_and_excludes_sibling_ranges():
    root = _timed("root", "AGENT", 1000, 2000, None, **{"nexent.trajectory.root": True})
    phase = {"nexent.node.kind": "phase"}
    items = [
        root, _timed("agent.prepare", "CHAIN", 1000, 1010, **phase),
        _timed("agent.execution.initialize", "CHAIN", 1011, 1014),
        _timed("agent.runtime.prepare", "CHAIN", 1015, 1020, **phase),
        _timed("agent.sandbox.initialize", "CHAIN", 1020, 1040, **phase),
        _timed("agent.sandbox.workspace", "CHAIN", 1038, 1045, **phase),
        _timed("loop", "CHAIN", 1045, 1900),
        _timed("context.assemble", "CHAIN", 1050, 1060, "loop", **{"input.value": "private"}),
        _timed("model.request.prepare", "CHAIN", 1060, 1080, "loop"),
        _timed("model", "LLM", 1100, 1200, "loop"),
        _timed("child", "AGENT", 1050, 1090),
    ]
    for name, parent, start, end in [
        ("later", "loop", 1201, 1310), ("nested", "child", 1050, 1090), ("crossing", "loop", 1080, 1101),
    ]:
        other = _timed(name, "CHAIN", start, end, parent)
        other["name"] = "context.assemble"
        items.append(other)
    result, _, coverage = build_nodes(request(*reversed(items)), conversation_id="123")
    assert coverage["complete"]
    nodes = {node["name"]: node for node in result}
    assert "agent.runtime.prepare" not in nodes
    runtime = nodes["agent.before_first_call"]
    assert runtime["duration_ms"] == 100
    assert runtime["attributes"]["nexent.runtime.timings_ms"] == {
        "initialize": 3, "build": 5, "context": 10, "request": 20, "other": 27, "separate": 35,
    }
    assert runtime["direct_child_count"] == 3
    assert nodes["root"]["model_call_count"] == 1
    assert nodes["model"]["parent_id"] == "root"
    assert not {"agent.execution.initialize", "model.request.prepare", "context.assemble"} & nodes.keys()
    assert "private" not in str(runtime)


@pytest.mark.parametrize("terminal", ["failed", "cancelled", "completed"])
def test_runtime_preparation_legacy_context_and_early_stop(terminal):
    root = _timed("root", "AGENT", 1000, 1200, None, **{
        "nexent.trajectory.root": True, "nexent.business_status": terminal,
    })
    setup = _timed("agent.runtime.prepare", "CHAIN", 1010, 1020, **{"nexent.node.kind": "phase"})
    context = _timed("context.assemble", "CHAIN", 1040, 1060)
    calls = [_timed("first", "TOOL", 1100, 1120)] if terminal == "completed" else []
    result, _, _ = build_nodes(request(root, setup, context, *calls), conversation_id="123")
    runtime, = [n for n in result if n["name"] == "agent.before_first_call"]
    assert runtime["duration_ms"] == (100 if calls else 200)
    assert sum(n["name"] == "agent.after_last_call" for n in result) == len(calls)
    assert runtime["attributes"]["nexent.runtime.timings_ms"] == {
        "build": 10, "context": 20, "other": 70 if calls else 170,
    }
    assert "nexent.runtime.segments_ms" not in runtime["attributes"]


@pytest.mark.parametrize("status", ["failed", "cancelled"])
def test_initialization_failure_before_build_retains_one_runtime_row(status):
    root = _timed("root", "AGENT", 1000, 1100, None, **{
        "nexent.trajectory.root": True, "nexent.business_status": status,
    })
    init = _timed("agent.execution.initialize", "CHAIN", 1010, 1020, **{"nexent.business_status": status})
    nodes, _, _ = build_nodes(request(root, init), conversation_id="123")
    agent, step = nodes
    assert step["name"] == "agent.before_first_call" and step["status"] == status
    assert step["attributes"]["nexent.runtime.timings_ms"] == {"initialize": 10, "other": 90}
    assert step["parent_id"] == agent["id"] and step["direct_child_count"] == 0
    assert agent["model_call_count"] == agent["tool_call_count"] == 0


@pytest.mark.parametrize("end", [None, 0, 1019, 1100, 1101])
def test_after_last_call_requires_all_calls_to_have_reliable_ends_and_a_positive_tail(end):
    root = _timed("agent.run", "AGENT", 1000, 1100, None)
    model = _timed("model", "LLM", 1010, 1040, "agent.run")
    tool = _timed("tool", "TOOL", 1020, end or 0, "agent.run")
    if end is None:
        tool.pop("endTimeUnixNano")
    nodes, _, _ = build_nodes(request(root, model, tool), conversation_id="123")
    assert [node["name"] for node in nodes] == ["agent.run", "agent.before_first_call", "model", "tool"]


def test_after_last_call_uses_span_end_not_request_duration_and_does_not_duplicate_recorded_phase():
    root = _timed("agent.run", "AGENT", 1000, 1043, None)
    model = _timed("model", "LLM", 1030, 1038, "agent.run", **{"nexent.duration_ms": 3})
    for extra in ([], [_timed("agent.after_last_call", "CHAIN", 1038, 1043, "agent.run",
                              **{"nexent.node.kind": "phase"})]):
        nodes, _, _ = build_nodes(request(root, model, *extra), conversation_id="123")
        after, = [node for node in nodes if node["name"] == "agent.after_last_call"]
        assert after["duration_ms"] == 5 and after["usage"] is None
        assert after["parent_id"] == "agent.run" and nodes[0]["direct_child_count"] == 3
        assert nodes[0]["model_call_count"] == 1 and nodes[0]["tool_call_count"] == 0


def test_folded_runtime_preserves_nested_sandbox_and_counts_its_time_once():
    phase = {"nexent.node.kind": "phase"}
    nodes, _, _ = build_nodes(request(
        _timed("agent.run", "AGENT", 1000, 1100, None),
        _timed("agent.runtime.prepare", "CHAIN", 1010, 1050, "agent.run", **phase),
        _timed("agent.sandbox.initialize", "CHAIN", 1020, 1030, "agent.runtime.prepare", **phase),
        _timed("model", "LLM", 1060, 1090, "agent.run"),
    ), conversation_id="123")
    root, before, sandbox, model, after = nodes
    assert sandbox["parent_id"] == before["id"] and before["direct_child_count"] == 1
    assert before["attributes"]["nexent.runtime.timings_ms"] == {"build": 30, "separate": 10, "other": 20}
    assert after["started_at"] == model["finished_at"] and root["direct_child_count"] == 3


def test_cleanup_starts_after_the_full_executor_even_if_the_tree_hides_it():
    nodes, _, _ = build_nodes(request(
        _timed("agent.run", "AGENT", 1000, 1200, None),
        _timed("python", "TOOL", 1050, 1190, "agent.run", **{"tool.name": "python_interpreter"}),
        _timed("read", "TOOL", 1060, 1170, "python", **{"tool.name": "read_file"}),
    ), conversation_id="123")
    assert [n["name"] for n in nodes] == ["agent.run", "agent.before_first_call", "read_file", "agent.after_last_call"]
    assert nodes[-1]["duration_ms"] == 10
    assert nodes[0]["tool_call_count"] == 2 and nodes[0]["business_tool_call_count"] == 1
