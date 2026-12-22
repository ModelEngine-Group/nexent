# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

from typing import Any, Dict, List

from contracts.integration.a2a_messages import A2AOutput


def extract_final_answer(events: List[Dict[str, Any]]) -> str:
    """Extract the accepted answer while skipping previews and diagnostic events."""
    output = A2AOutput()
    for event in events:
        output.observe(event)
    return output.finish()


def coalesce_consecutive_events(events: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Merge adjacent string-content events with identical non-content fields."""
    coalesced = []
    for event in events:
        content = event.get("content")
        if not isinstance(content, str) or not coalesced:
            coalesced.append(dict(event))
            continue

        previous = coalesced[-1]
        previous_content = previous.get("content")
        if (
            isinstance(previous_content, str)
            and event.get("type") == previous.get("type")
            and {key: value for key, value in event.items() if key != "content"}
            == {key: value for key, value in previous.items() if key != "content"}
        ):
            previous["content"] += content
        else:
            coalesced.append(dict(event))
    return coalesced


def build_agent_run_event_parts(
    events: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """Represent every agent/run event as an A2A JSON data part."""
    return [
        {
            "data": event,
            "mediaType": "application/json",
        }
        for event in events
    ]
