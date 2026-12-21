-- Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

-- Queued first turns have no prepared message index and are absent from the projection index.
CREATE INDEX IF NOT EXISTS idx_conversation_admission_first_turn_pending
    ON nexent.conversation_run_admission_t (conversation_id)
    WHERE status IN ('first_queued', 'first_preparing', 'dispatching') AND delete_flag = 'N';
