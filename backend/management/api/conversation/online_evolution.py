# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Conversation-scoped consent for future online analysis."""

from typing import Annotated

from fastapi import APIRouter, Header, Path

from contracts.reply_trace import OnlineSwitch
from management.db.conversation.reply import update_switch
from management.services.permission.identity.session import get_current_user_id

router = APIRouter(prefix="/conversations")


@router.patch("/{conversation_id}/online-evolution")
async def set_online_evolution(conversation_id: Annotated[int, Path(gt=0)], request: OnlineSwitch,
                               authorization: str | None = Header(None)):
    user_id, tenant_id = get_current_user_id(authorization)
    return update_switch(conversation_id, request.enabled, request.expected_epoch, user_id, tenant_id)
