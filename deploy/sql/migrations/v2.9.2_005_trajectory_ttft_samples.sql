-- Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

-- Leave historical rows pending. Ops fills verified samples in short batches.
ALTER TABLE nexent.trajectory_execution_t
    ADD COLUMN IF NOT EXISTS ttft_samples DOUBLE PRECISION[];

COMMENT ON COLUMN nexent.trajectory_execution_t.ttft_samples IS
    'Verified model TTFT values in ms, including zero. NULL means not projected, an empty array means no samples.';

-- Only pending readable executions need an archive lookup. Completed rows leave this index.
CREATE INDEX IF NOT EXISTS idx_trajectory_pending_ttft
    ON nexent.trajectory_execution_t (trajectory_id)
    WHERE delete_flag = 'N' AND ttft_samples IS NULL
      AND status IN ('success', 'error', 'cancelled', 'partial');
