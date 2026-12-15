# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Tests for all context item handler implementations."""

import math

import pytest

from nexent.core.agents.context.context_item import (
    AuthorityTier,
    ContextItem,
    ContextItemType,
    RepresentationTier,
)
from nexent.core.agents.context.reducer_models import ReductionResult

from nexent.core.agents.context.handlers import (
    ExternalAgentHandler,
    HistoryTurnHandler,
    KnowledgeBaseHandler,
    WorkerAgentHandler,
    MemoryHandler,
    SkillHandler,
    SystemPromptHandler,
    ToolCallResultHandler,
    ToolHandler,
)


ALL_HANDLERS = [
    SystemPromptHandler,
    ToolHandler,
    SkillHandler,
    MemoryHandler,
    KnowledgeBaseHandler,
    WorkerAgentHandler,
    ExternalAgentHandler,
    HistoryTurnHandler,
    ToolCallResultHandler,
]

MANDATORY_HANDLERS = [SystemPromptHandler]

NON_MANDATORY_HANDLERS = [
    ToolHandler,
    SkillHandler,
    MemoryHandler,
    KnowledgeBaseHandler,
    WorkerAgentHandler,
    ExternalAgentHandler,
    HistoryTurnHandler,
    ToolCallResultHandler,
]


def _make_item(handler_cls):
    """Create a ContextItem matching the handler's first supported type."""
    handler = handler_cls()
    item_type = handler.supported_types()[0]
    return ContextItem(
        item_id=f"test-{item_type.value}",
        item_type=item_type,
        content=f"content for {item_type.value}",
        token_estimate=100,
    )



class TestHandlerScore:
    """Tests for handler score() method."""

    @pytest.mark.parametrize("handler_cls", ALL_HANDLERS, ids=lambda h: h.__name__)
    def test_handler_score_returns_float(self, handler_cls):
        handler = handler_cls()
        item = _make_item(handler_cls)
        result = handler.score(item, "test query", {})
        assert isinstance(result, float)

class TestHandlerReduce:
    """Tests for handler reduce() method."""

    @pytest.mark.parametrize("handler_cls", ALL_HANDLERS, ids=lambda h: h.__name__)
    def test_handler_reduce_returns_reduction_result(self, handler_cls):
        handler = handler_cls()
        item = _make_item(handler_cls)
        result = handler.reduce(item, RepresentationTier.FULL, 1000)
        assert isinstance(result, ReductionResult)


@pytest.mark.parametrize(
    "content, expected",
    [
        (None, []),
        (
            {"user_query": "Only a question"},
            [{"role": "user", "content": [{"type": "text", "text": "Only a question"}]}],
        ),
        (
            {"assistant_response": "Only an answer"},
            [{"role": "assistant", "content": [{"type": "text", "text": "Only an answer"}]}],
        ),
    ],
)
def test_history_turn_to_messages_handles_missing_parts(content, expected):
    item = ContextItem(
        item_id="history-2",
        item_type=ContextItemType.HISTORY_TURN,
        content=content,
    )

    assert HistoryTurnHandler().to_messages(item) == expected


def test_tool_call_result_to_messages_uses_empty_values_for_missing_content():
    item = ContextItem(
        item_id="tool-result-2",
        item_type=ContextItemType.TOOL_CALL_RESULT,
        content=None,
    )

    message = ToolCallResultHandler().to_messages(item)
    assert message[0]["content"][0]["text"] == "[Tool Call]\n\n\n[Execution Result]\n"
