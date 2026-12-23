-- Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

-- Allow the sandbox policy object while preserving validation for existing settings.
ALTER TABLE nexent.sys_configuration_t
    DROP CONSTRAINT IF EXISTS ck_sys_configuration_value_type,
    ADD CONSTRAINT ck_sys_configuration_value_type CHECK (
        (configuration_key IN ('NL2AGENT_RESOURCE_DENYLIST', 'SANDBOX_NETWORK_ALLOWLIST')
            AND jsonb_typeof(configuration_value) = 'object')
        OR (configuration_key NOT IN ('NL2AGENT_RESOURCE_DENYLIST', 'SANDBOX_NETWORK_ALLOWLIST')
            AND jsonb_typeof(configuration_value) IN ('number', 'boolean'))
    );

COMMENT ON COLUMN nexent.sys_configuration_t.configuration_value IS
    'Validated scalar or structured resource denylist and sandbox network allowlist settings';

CREATE TABLE IF NOT EXISTS nexent.sys_sandbox_proxy_lease_t (
    owner_id VARCHAR(64) PRIMARY KEY,
    policy_version BIGINT NOT NULL,
    expires_at TIMESTAMP NOT NULL,
    create_time TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    update_time TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    created_by VARCHAR(100) NOT NULL DEFAULT 'runtime',
    updated_by VARCHAR(100) NOT NULL DEFAULT 'runtime',
    delete_flag VARCHAR(1) NOT NULL DEFAULT 'N'
);

-- Align existing leases when the migration is replayed.
ALTER TABLE nexent.sys_sandbox_proxy_lease_t
    DROP CONSTRAINT IF EXISTS sys_sandbox_proxy_lease_t_policy_version_check,
    ALTER COLUMN expires_at TYPE TIMESTAMP;

COMMENT ON TABLE nexent.sys_sandbox_proxy_lease_t IS 'Effective sandbox policy reported by each Runtime process';
COMMENT ON COLUMN nexent.sys_sandbox_proxy_lease_t.owner_id IS 'Runtime process epoch that owns a proxy lease';
COMMENT ON COLUMN nexent.sys_sandbox_proxy_lease_t.policy_version IS 'Allowlist revision installed in the Runtime proxy';
COMMENT ON COLUMN nexent.sys_sandbox_proxy_lease_t.expires_at IS 'Database-side expiry that conservatively covers the local forwarding deadline';
COMMENT ON COLUMN nexent.sys_sandbox_proxy_lease_t.create_time IS 'Creation time';
COMMENT ON COLUMN nexent.sys_sandbox_proxy_lease_t.update_time IS 'Last lease renewal time';
COMMENT ON COLUMN nexent.sys_sandbox_proxy_lease_t.created_by IS 'Service that created the lease';
COMMENT ON COLUMN nexent.sys_sandbox_proxy_lease_t.updated_by IS 'Service that renewed the lease';
COMMENT ON COLUMN nexent.sys_sandbox_proxy_lease_t.delete_flag IS 'Soft-delete marker for explicitly retired leases';
