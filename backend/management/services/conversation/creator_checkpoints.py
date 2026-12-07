# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Project creator SSE through the shared checkpoint writer."""

from infrastructure.agent_output.creator_checkpoints import checkpoint_creator_stream as _checkpoint_stream
from management.db.conversation.repository import checkpoint_creator_message
from nexent.core.concurrency import run_blocking


def checkpoint_creator_stream(stream, *, message_id, conversation_id, user_id):
    return _checkpoint_stream(stream, message_id=message_id, conversation_id=conversation_id, user_id=user_id,
                              write_checkpoint=checkpoint_creator_message, dispatch=run_blocking)
