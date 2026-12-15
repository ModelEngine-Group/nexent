-- Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

-- Locate one user question per logical turn in descending cursor order.
CREATE INDEX IF NOT EXISTS idx_conversation_message_question_turn
    ON nexent.conversation_message_t
    (conversation_id, (COALESCE((message_index >> 1)::bigint, 2147483648::bigint + message_id)) DESC, message_id)
    WHERE delete_flag = 'N' AND message_role = 'user';
