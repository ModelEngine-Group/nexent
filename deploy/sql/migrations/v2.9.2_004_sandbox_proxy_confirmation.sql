-- Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

-- Existing owners stay visible but cannot certify a revision until renewed.
ALTER TABLE nexent.sys_sandbox_proxy_lease_t
    ADD COLUMN IF NOT EXISTS confirmed_until TIMESTAMP;

ALTER TABLE nexent.sys_sandbox_proxy_lease_t
    ALTER COLUMN confirmed_until TYPE TIMESTAMP;

COMMENT ON COLUMN nexent.sys_sandbox_proxy_lease_t.confirmed_until IS
    'Conservative local forwarding deadline for a fully installed revision. NULL for partial or legacy receipts.';
