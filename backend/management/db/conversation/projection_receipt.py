# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Compatibility imports for callers of the original receipt store."""

from infrastructure.rdb.conversation_projection_receipt import (
    ConversationProjectionReceipt as ConversationProjectionReceipt,
    find_projection_receipts as find_projection_receipts,
    projection_payload_digest as projection_payload_digest,
)
