# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Canonical system prefixes preserve instructions and unrelated message boundaries."""

import json

import pytest

from nexent.core.model_service.adapters.openai_chat import ModelAdapterError, OpenAIChatAdapter
from nexent.core.model_service.contracts import ModelMessage, ModelRequest, ToolCall, ToolDefinition


def message(role, text):
    return ModelMessage(semantic_role=role, content_parts=[{"type": "text", "text": text}])


def prepare(profile, messages, *, stream=False, tools=()):
    request = ModelRequest(request_id="system-prefix", outlet_id=profile.outlet_id,
                           config_revision=profile.config_revision, messages=messages,
                           stream=stream, tools=list(tools))
    before = request.model_dump()
    prepared = OpenAIChatAdapter().prepare_http_request(request, profile)
    assert request.model_dump() == before
    assert json.loads(prepared.body_bytes) == prepared.json_body
    return prepared.json_body


@pytest.mark.parametrize("stream", [False, True])
def test_instruction_fragments_become_one_ordered_system_message(protocol_profile, stream):
    body = prepare(protocol_profile, [
        message("platform_instruction", "Execution protocol"),
        message("application_instruction", "Agent instructions"),
        message("application_instruction", "Knowledge summary"),
        message("user_input", "Hello"),
    ], stream=stream)
    assert body["messages"] == [
        {"role": "system", "content": "Execution protocol\n\nAgent instructions\n\nKnowledge summary"},
        {"role": "user", "content": "Hello"},
    ]
    assert body["stream"] is stream


@pytest.mark.parametrize("prefix", [[], [message("platform_instruction", "Only instruction")]])
def test_empty_or_single_prefix_keeps_existing_wire_shape(protocol_profile, prefix):
    body = prepare(protocol_profile, [*prefix, message("user_input", "Hello")])
    assert body["messages"] == ([{"role": "system", "content": "Only instruction"}] if prefix else []) + [
        {"role": "user", "content": "Hello"},
    ]


def test_only_leading_systems_merge_without_moving_historical_instructions(protocol_profile):
    body = prepare(protocol_profile, [
        message("system", "First"), message("system", "Second"), message("user", "Question"),
        message("system", "Historical one"), message("system", "Historical two"),
        message("assistant", "Answer"), message("user", "Follow-up"),
    ])
    assert body["messages"] == [
        {"role": "system", "content": "First\n\nSecond"}, {"role": "user", "content": "Question"},
        {"role": "system", "content": "Historical one"}, {"role": "system", "content": "Historical two"},
        {"role": "assistant", "content": "Answer"}, {"role": "user", "content": "Follow-up"},
    ]


def test_nonleading_systems_are_not_merged_or_hoisted(protocol_profile):
    body = prepare(protocol_profile, [message("user", "Question"), message("system", "First"),
                                      message("system", "Second")])
    assert body["messages"] == [{"role": "user", "content": "Question"},
                               {"role": "system", "content": "First"},
                               {"role": "system", "content": "Second"}]


def test_structured_prefix_preserves_cache_metadata_media_and_separators(protocol_profile):
    cached = {"type": "text", "text": "Cached", "cache_control": {"type": "ephemeral"}}
    image = {"type": "image_url", "image_url": {"url": "https://example.test/image.png"}}
    body = prepare(protocol_profile, [
        message("system", "Protocol"),
        ModelMessage(semantic_role="application_instruction", content_parts=[cached, image]),
        message("system", "Policy"), message("user", "Hello"),
    ])
    assert body["messages"][0] == {"role": "system", "content": [
        {"type": "text", "text": "Protocol"}, {"type": "text", "text": "\n\n"}, cached, image,
        {"type": "text", "text": "\n\n"}, {"type": "text", "text": "Policy"},
    ]}


def test_tool_calls_results_and_definitions_survive_prefix_merge(protocol_profile):
    values = protocol_profile.model_dump()
    values["capabilities"]["tools"]["status"] = "supported"
    profile = type(protocol_profile).model_validate(values)
    tool = ToolDefinition(name="lookup", description="Find data", input_schema={"type": "object"})
    call = ToolCall(provider_call_id="call-1", index=0, name="lookup", raw_arguments="{}")
    body = prepare(profile, [
        message("platform_instruction", "Protocol"), message("application_instruction", "Policy"),
        message("user", "Find data"), ModelMessage(semantic_role="assistant", tool_calls=[call]),
        ModelMessage(semantic_role="tool_result", tool_call_id="call-1",
                     content_parts=[{"type": "text", "text": "Found"}]),
    ], tools=[tool])
    assert body["messages"][0] == {"role": "system", "content": "Protocol\n\nPolicy"}
    assert body["messages"][2:] == [
        {"role": "assistant", "content": None, "tool_calls": [
            {"id": "call-1", "type": "function", "function": {"name": "lookup", "arguments": "{}"}},
        ]},
        {"role": "tool", "content": "Found", "tool_call_id": "call-1"},
    ]
    assert body["tools"] == [{"type": "function", "function": {
        "name": "lookup", "description": "Find data", "parameters": {"type": "object"},
    }}]


def test_invalid_system_content_still_fails_validation(protocol_profile):
    with pytest.raises(ModelAdapterError, match="MODEL_CONTENT_UNSUPPORTED"):
        prepare(protocol_profile, [message("system", "Protocol"),
                                  ModelMessage(semantic_role="application_instruction",
                                               content_parts=[{"type": "unknown", "text": "invalid"}]),
                                  message("user", "Hello")])
