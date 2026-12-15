# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Encode only server-issued NL2Agent cards and state events as trusted receipts."""

import json
from uuid import uuid4

from infrastructure.nl2agent_tool_config import NL2AGENT_RECEIPT_KEY


def extract_nl2agent_receipt(output: str, run_id: str, conversation_id: str, *, card: bool = False):
    if not run_id:
        return None
    if card:
        if not output.startswith("<nl2a>\n"):
            return None
        payload, _, content = output.removeprefix("<nl2a>\n").partition("\n</nl2a>\n")
    else:
        content, delimiter, payload = output.partition("\n<nl2a_state>")
        if not delimiter:
            return None
        payload = payload.removesuffix("</nl2a_state>")
    return content, {
        NL2AGENT_RECEIPT_KEY: {
            "event_id": uuid4().hex, "run_id": run_id, "conversation_id": conversation_id,
            "payload": json.loads(payload),
        },
    }
