# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import json
from copy import deepcopy

from nexent.core.agents.context import ContextItemInput, ContextManager
from nexent.core.agents.context.native_history import decode_history_event


def test_native_history_preserves_original_result_and_argument_literals():
    arguments = {"path": r"C:\tmp\report.txt", "pattern": r"\d+"}
    result = r"C:\tmp\report.txt" + "\nmatched"
    common = {
        "schema_version": 1, "runtime_mode": "native_agent", "agent_core": "jiuwen",
        "turn_id": "old-turn", "local_call_id": "local-1", "tool_call_id": "local-1",
        "provider_call_id": "provider-1",
    }
    records = []
    for kind, data in (
        ("tool", {"tool_name": "search", "raw_arguments": json.dumps(arguments),
                  "call_group_id": "step-1", "call_count": 1, "call_index": 0}),
        ("tool_result", {"is_error": False, "result": result}),
    ):
        record = {"record_type": kind, "tool_call_id": "local-1",
                  "content": json.dumps({**common, "type": kind, **data})}
        record["execution_event"] = decode_history_event(record)
        records.append(record)
    original = deepcopy(records)
    messages = _render(records)
    assert json.loads(messages[1]["tool_calls"][0]["function"]["arguments"]) == arguments
    assert messages[2] == {"role": "tool", "tool_call_id": "provider-1", "content": result}
    assert records == original


def test_legacy_logs_stay_in_storage_and_out_of_model_messages():
    records = [{"record_type": "tool", "content": "unbound call"},
               {"record_type": "execution_logs", "content": "trace-only sentinel"}]
    original = deepcopy(records)
    messages = _render(records)
    assert [message["role"] for message in messages] == ["user", "assistant"]
    assert records == original


def _render(records):
    turn = ContextItemInput(id="old-turn", type="conversation_turn", content={
        "user_message": "Find a match", "assistant_final_answer": "Found",
        "user_message_id": 1, "assistant_message_id": 2, "execution_records": records,
    })
    return ContextManager(message_format="openai_chat_completions").build_context_messages([turn])
