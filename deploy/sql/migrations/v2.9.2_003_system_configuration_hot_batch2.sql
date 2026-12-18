-- Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

-- Seed the hot-updatable system configuration batch two.
-- The startup environment import runs before this file and may already have
-- inserted values changed in the deployment environment. Never overwrite an
-- existing row, and never revive a row that was explicitly soft-deleted.

BEGIN;

SELECT pg_advisory_xact_lock(hashtext('nexent_system_configuration'));

INSERT INTO nexent.sys_configuration_t (
    configuration_key,
    configuration_value,
    created_by,
    updated_by,
    delete_flag
)
SELECT seed.configuration_key, seed.configuration_value, 'system', 'system', 'N'
FROM (
    VALUES
    ('AGENT_AUTOMATION_POLL_INTERVAL_SECONDS', '5'::jsonb),
    ('AGENT_AUTOMATION_MAX_CONCURRENT_RUNS', '2'::jsonb),
    ('AGENT_AUTOMATION_LEASE_SECONDS', '120'::jsonb),
    ('AGENT_AUTOMATION_SHUTDOWN_GRACE_SECONDS', '30'::jsonb),
    ('DREAMING_SCHEDULER_POLL_SECONDS', '5.0'::jsonb),
    ('DREAMING_SCHEDULER_LEASE_SECONDS', '120.0'::jsonb),
    ('DREAMING_SCHEDULER_MAX_CONCURRENCY', '1'::jsonb),
    ('AGENT_AUTOMATION_DEFAULT_TIMEOUT_SECONDS', '1800'::jsonb),
    ('AGENT_AUTOMATION_MIN_INTERVAL_SECONDS', '5'::jsonb),
    ('DOCUMENT_DELETE_DRAIN_TIMEOUT_S', '30.0'::jsonb),
    ('DOCUMENT_DELETE_RETRY_INTERVAL_S', '2.0'::jsonb),
    ('NORTHBOUND_IDEMPOTENCY_TTL_SECONDS', '600'::jsonb),
    ('MMR_LAMBDA', '0.7'::jsonb),
    ('MMR_CANDIDATE_TOP_K', '10'::jsonb),
    ('MMR_FINAL_TOP_K', '5'::jsonb),
    ('MMR_DUPLICATE_THRESHOLD', '0.92'::jsonb),
    ('MEMORY_TOKEN_BUDGET', '2000'::jsonb),
    ('RECENCY_HALF_LIFE_DAYS', '14'::jsonb),
    ('DREAMING_MAX_AGE_DAYS', '30'::jsonb),
    ('DREAMING_SUMMARIZATION_BACKOFF_BASE_SECONDS', '1.0'::jsonb),
    ('HIDE_HOME_PAGE', 'true'::jsonb),
    ('TAG_DOCUMENT_PROJECTION_ENABLED', 'true'::jsonb),
    ('A2A_AGENT_INVOCATION_TIMEOUT_SECONDS', '900.0'::jsonb)
) AS seed(configuration_key, configuration_value)
WHERE NOT EXISTS (
    SELECT 1
    FROM nexent.sys_configuration_t AS existing
    WHERE existing.configuration_key = seed.configuration_key
);

COMMIT;
