-- Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

ALTER TABLE nexent.memory_records_t
    ADD COLUMN IF NOT EXISTS source_turn_time varchar(64);

COMMENT ON COLUMN nexent.memory_records_t.source_turn_time IS
    'Original conversation turn timestamp in ISO 8601 with its local UTC offset, independent of memory content and insertion time.';
