-- Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

-- Run after the same-version merged baseline creates the execution table.

ALTER TABLE nexent.trajectory_execution_t
    ADD COLUMN IF NOT EXISTS ttft_samples JSONB;

COMMENT ON COLUMN nexent.trajectory_execution_t.ttft_samples IS
    'Measured model TTFT samples as model/ms objects; NULL before projection, empty array when none are known';
