# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Replay records committed atomically with assistant message projections."""

import hashlib
import json
from datetime import date
from decimal import Decimal
from uuid import UUID

from sqlalchemy import or_, select

from infrastructure.rdb.conversation_projection_receipt import (
    ConversationProjectionReceipt as ConversationProjectionReceipt,
)


def find_projection_receipts(session, run_id: str, message_id: int):
    receipt = ConversationProjectionReceipt
    return session.scalars(
        select(receipt).where(
            or_(receipt.run_id == run_id, receipt.message_id == message_id),
            receipt.delete_flag == "N",
        )
    ).all()



def _json_value(value):
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, (Decimal, UUID)):
        return str(value)
    raise TypeError(f"Unsupported assistant projection value: {type(value).__name__}")


def projection_payload_digest(payload: dict) -> str:
    """Hash a canonical representation without storing the message twice."""
    encoded = json.dumps(
        payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=_json_value,
    ).encode("utf-8")
    return hashlib.sha256(b"assistant-projection-v1\0" + encoded).hexdigest()
