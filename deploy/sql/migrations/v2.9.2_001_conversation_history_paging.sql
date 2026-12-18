-- Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

-- User and assistant positions share a turn key. Legacy NULL positions sort last.
CREATE INDEX IF NOT EXISTS idx_conversation_message_history_turn
    ON nexent.conversation_message_t
    (conversation_id, (COALESCE((message_index >> 1)::bigint, 2147483648::bigint + message_id)))
    WHERE delete_flag = 'N';

CREATE INDEX IF NOT EXISTS idx_conversation_source_search_message
    ON nexent.conversation_source_search_t (message_id)
    WHERE delete_flag = 'N';

CREATE INDEX IF NOT EXISTS idx_conversation_source_image_message
    ON nexent.conversation_source_image_t (message_id)
    WHERE delete_flag = 'N';
