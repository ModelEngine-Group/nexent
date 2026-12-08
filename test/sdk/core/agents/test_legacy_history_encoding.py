# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import json
from copy import deepcopy

from nexent.core.agents.context.history_facts import turn_execution_text


def test_known_tool_history_unwraps_json_without_changing_literal_values():
    arguments = {"path": r"C:\tmp\report.txt", "pattern": r"\d+"}
    envelope = {
        "schema_version": 1, "runtime_mode": "native_agent", "agent_core": "jiuwen",
        "type": "tool", "tool_name": "search", "tool_call_id": "call-1",
        "tool_arguments": json.dumps(arguments), "raw_arguments": json.dumps(arguments),
    }
    result = r"C:\tmp\report.txt" + "\n" + "matched"
    records = [
        {"record_type": "tool", "tool_call_id": "call-1", "unit_index": 4, "content": json.dumps(envelope)},
        {"record_type": "tool_result", "tool_call_id": "call-1", "unit_index": 5, "content": json.dumps({
            **{key: envelope[key] for key in ("schema_version", "runtime_mode", "agent_core", "tool_call_id")},
            "type": "tool_result", "is_error": False, "result": result,
        })},
    ]
    original = deepcopy(records)

    rendered = turn_execution_text({"execution_records": records})
    payload = json.loads(rendered.splitlines()[-2])

    assert payload[0]["content"]["tool_arguments"] == arguments
    assert "raw_arguments" not in payload[0]["content"]
    assert payload[1]["content"]["result"] == result
    assert [record["tool_call_id"] for record in payload] == ["call-1", "call-1"]
    assert rendered.count("\\") < json.dumps(records, ensure_ascii=False).count("\\")
    assert records == original


def test_unknown_or_unbound_history_is_preserved_as_text():
    records = [
        {"record_type": "tool", "content": '{"code":"\\\\d+"}'},
        {"record_type": "tool", "content": "unparseable"},
        {"record_type": "tool", "tool_call_id": "call-1", "content": json.dumps({
            "schema_version": 1, "runtime_mode": "native_agent", "agent_core": "jiuwen",
            "type": "tool", "tool_call_id": "different", "tool_arguments": {},
        })},
    ]

    rendered = turn_execution_text({"execution_records": records})

    assert json.loads(rendered.splitlines()[-2]) == records
