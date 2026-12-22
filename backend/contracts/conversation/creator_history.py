# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Project a Creator answer branch and validate its referenced card."""

import json

from contracts.conversation.messages import HistoryItem


def creator_history_context(history, retry_index=None):
    """Keep the selected answer branch and its structured questions model-visible."""
    selected = {}
    for message in history.get("message_records", []):
        index = message.get("message_index", 0)
        if retry_index is None or index < retry_index:
            selected[index] = message
    result = []
    for _, message in sorted(selected.items()):
        content = message.get("message_content") or ""
        if message.get("role") == "assistant":
            card = next(
                (
                    unit
                    for unit in message.get("units", [])
                    if unit.get("unit_type") == "nl2a"
                ),
                None,
            )
            if card:
                content = card["unit_content"]
        result.append(HistoryItem(role=message["role"], content=content))
    return result


def validate_creator_card_action(history, query):
    try:
        action = json.loads(query)
    except (TypeError, json.JSONDecodeError):
        return
    if (
        not isinstance(action, dict)
        or action.get("type") != "nl2agent_card_action"
        or not action.get("card_id")
    ):
        return
    messages = history.get("message_records", [])
    latest = max(
        (m for m in messages if m.get("role") == "assistant"),
        key=lambda m: m["message_id"],
        default=None,
    )
    if latest is None:
        raise ValueError("Card action has no originating answer")
    cards = [
        json.loads(unit["unit_content"])
        for unit in latest.get("units", [])
        if unit.get("unit_type") == "nl2a"
    ]
    if not any(
        card.get("card_id") == action["card_id"]
        and card.get("agent_id") == action.get("agent_id")
        and card.get("subtype") == action.get("subtype")
        for card in cards
    ):
        raise ValueError(
            "Card action is stale or does not belong to the current answer"
        )
