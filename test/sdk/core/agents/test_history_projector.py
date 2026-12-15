# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Unit tests for HistoryProjector.

Verifies that HistoryProjector correctly projects conversation history
units into ContextItem instances for model_context and chat purposes.
"""

import json
import pytest

from nexent.core.agents.context.history_projector import HistoryProjector
from nexent.core.agents.context.context_item import (
    AuthorityTier,
    ContextItem,
    ContextItemType,
    RepresentationTier,
)
from nexent.core.agents.context.handlers import register_all


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def make_unit(
    unit_id=1,
    unit_type="user_input",
    unit_content="hello",
    message_id=1,
    step_index=1,
):
    """Build a minimal unit dict matching the database row shape."""
    return {
        "unit_id": unit_id,
        "unit_type": unit_type,
        "unit_content": unit_content,
        "message_id": message_id,
        "step_index": step_index,
    }


def make_tool_call_unit(
    unit_id=1,
    tool_call="web_search('AI')",
    execution_result="result: found AI",
    message_id=1,
    step_index=1,
):
    """Build a merged tool_call unit with JSON unit_content."""
    return {
        "unit_id": unit_id,
        "unit_type": "tool_call",
        "unit_content": json.dumps({
            "tool_call": tool_call,
            "execution_result": execution_result,
        }),
        "message_id": message_id,
        "step_index": step_index,
    }


def make_query_fn(units):
    """Return a query_units_fn closure over a fixed list of units."""
    def query_fn(conversation_id, message_id=None):
        if message_id is not None:
            return [u for u in units if u.get("message_id") == message_id]
        return units
    return query_fn


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture(autouse=True)
def ensure_handlers():
    """Register all item handlers so ItemHandlerRegistry.get() succeeds."""
    register_all()


# ===================================================================
# 1. Basic Projection Tests
# ===================================================================

class TestBasicProjection:
    """Tests for core model_context projection behavior."""

    def test_project_invalid_purpose(self):
        """Unknown purpose raises ValueError."""
        projector = HistoryProjector(make_query_fn([]))
        with pytest.raises(ValueError, match="Unknown purpose"):
            projector.project(conversation_id=1, purpose="invalid_purpose")


# ===================================================================
# 2. Tool Call Result Tests
# ===================================================================

class TestToolCallResult:
    """Tests for merged tool_call rows into TOOL_CALL_RESULT items."""

    def test_tool_call_result_single(self):
        """Single merged tool_call row produces one TOOL_CALL_RESULT."""
        units = [
            make_unit(unit_id=1, unit_type="user_input", unit_content="search", message_id=1, step_index=1),
            make_unit(unit_id=2, unit_type="final_answer", unit_content="done", message_id=1, step_index=1),
            make_tool_call_unit(unit_id=3, tool_call="web_search('AI')", execution_result="result: found AI", message_id=1, step_index=1),
        ]
        projector = HistoryProjector(make_query_fn(units))
        items = projector.project(conversation_id=1, purpose="model_context")

        tool_results = [i for i in items if i.item_type == ContextItemType.TOOL_CALL_RESULT]
        assert len(tool_results) == 1
        assert tool_results[0].content["tool_call"] == "web_search('AI')"
        assert tool_results[0].content["execution_result"] == "result: found AI"

    def test_tool_call_result_invalid_json_skipped(self):
        """tool_call row with invalid JSON is skipped."""
        units = [
            make_unit(unit_id=1, unit_type="user_input", unit_content="q", message_id=1, step_index=1),
            make_unit(unit_id=2, unit_type="final_answer", unit_content="a", message_id=1, step_index=1),
            {
                "unit_id": 3,
                "unit_type": "tool_call",
                "unit_content": "not valid json",
                "message_id": 1,
                "step_index": 1,
            },
        ]
        projector = HistoryProjector(make_query_fn(units))
        items = projector.project(conversation_id=1, purpose="model_context")

        tool_results = [i for i in items if i.item_type == ContextItemType.TOOL_CALL_RESULT]
        assert len(tool_results) == 0

# ===================================================================
# 3. Chat Context Tests
# ===================================================================


# ===================================================================
# 4. Grouping Tests
# ===================================================================


# ===================================================================
# 5. Item Validation Tests
# ===================================================================


# ===================================================================
# 6. Chat Projection Completeness Tests
# ===================================================================

class TestChatProjectionCompleteness:
    """Verify chat projection produces sufficient content for UI reconstruction."""

    def test_chat_projection_source_refs_cover_all_included_units(self):
        """source_refs list contains references to ALL units included in the content."""
        units = [
            make_unit(unit_id=10, unit_type="user_input", unit_content="Q", message_id=1, step_index=1),
            make_unit(unit_id=20, unit_type="model_output_thinking", unit_content="think", message_id=1, step_index=1),
            make_unit(unit_id=30, unit_type="model_output_code", unit_content="code", message_id=1, step_index=1),
            make_unit(unit_id=40, unit_type="final_answer", unit_content="A", message_id=1, step_index=1),
        ]
        projector = HistoryProjector(make_query_fn(units))
        items = projector.project(conversation_id=1, purpose="chat")

        assert len(items) == 1
        turn = items[0]

        expected_refs = {"unit:10", "unit:20", "unit:30", "unit:40"}
        assert set(turn.source_refs) == expected_refs
        assert len(turn.source_refs) == len(turn.content["units"])


if __name__ == "__main__":
    pytest.main([__file__])
