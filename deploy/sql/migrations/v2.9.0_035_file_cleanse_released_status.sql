-- Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

-- The cleanup worker records released after confirming private artifact absence.
ALTER TABLE nexent.file_cleanse_job_t
    DROP CONSTRAINT IF EXISTS ck_file_cleanse_job_1,
    ADD CONSTRAINT ck_file_cleanse_job_1
        CHECK (status IN ('queued', 'running', 'completed', 'failed', 'cancelled', 'released'));
