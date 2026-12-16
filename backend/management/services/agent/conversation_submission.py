# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Claim a conversation submission through the shared admission workflow."""

from infrastructure.web.server.conversation_submission import (
    submit_conversation as _submit_conversation,
)


async def submit_conversation(payload, user_id, tenant_id, dispatch, *, include_claim_headers=True):
    return await _submit_conversation(
        payload, user_id, tenant_id, dispatch, owner="management", include_claim_headers=include_claim_headers,
    )
