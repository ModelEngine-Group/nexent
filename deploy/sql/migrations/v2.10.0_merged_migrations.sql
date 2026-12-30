-- Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

-- Nexent merged SQL migrations: v2.10.0
-- Previous consolidated migration: v2.9.0_merged_migrations.sql
-- Business SQL and deployment order are retained; ledger guards include merged receipts.
-- Leading copyright lines appear once above. The marked psql include is
-- expanded at its original position; source hashes identify original files.
-- Do not reorder or rewrite sections without equivalence validation.

-- Source migration: v2.9.0_010_file_cleanse_job.sql
-- Source SHA-256: 0dd080a15a4341c22a84a19ec80799595ddabbfc971787742581caedf76a09b2


CREATE TABLE IF NOT EXISTS nexent.file_cleanse_job_t (
	id SERIAL NOT NULL,
	job_id VARCHAR(32) NOT NULL,
	tenant_id VARCHAR(100) NOT NULL,
	user_id VARCHAR(100) NOT NULL,
	run_id VARCHAR(38) NOT NULL,
	request_hash VARCHAR(64) NOT NULL,
	request_payload JSONB NOT NULL,
	parser_version VARCHAR(128) NOT NULL,
	status VARCHAR(30) NOT NULL,
	reconcile_required BOOLEAN NOT NULL,
	attempt_id VARCHAR(32),
	owner_id VARCHAR(100),
	lease_until TIMESTAMP WITH TIME ZONE,
	artifact JSONB,
	error_code VARCHAR(128),
	revision INTEGER NOT NULL,
	create_time TIMESTAMP WITHOUT TIME ZONE DEFAULT now() NOT NULL,
	update_time TIMESTAMP WITHOUT TIME ZONE DEFAULT now() NOT NULL,
	created_by VARCHAR(100) NOT NULL,
	updated_by VARCHAR(100) NOT NULL,
	delete_flag VARCHAR(1) DEFAULT 'N' NOT NULL,
	PRIMARY KEY (id),
	UNIQUE (job_id),
	CONSTRAINT ck_file_cleanse_job_1 CHECK (status IN ('queued','running','completed','failed','cancelled')),
	CONSTRAINT ck_file_cleanse_job_2 CHECK (revision > 0),
	CONSTRAINT ck_file_cleanse_job_3 CHECK ((status = 'completed') = (artifact IS NOT NULL)),
	CONSTRAINT ck_file_cleanse_job_4 CHECK (status <> 'running' OR (owner_id IS NOT NULL AND attempt_id IS NOT NULL AND lease_until IS NOT NULL)),
	CONSTRAINT ck_file_cleanse_job_5 CHECK (jsonb_typeof(request_payload) = 'object'),
	CONSTRAINT ck_file_cleanse_job_6 CHECK (octet_length(request_payload::text) <= 16384),
	CONSTRAINT ck_file_cleanse_job_7 CHECK (artifact IS NULL OR (jsonb_typeof(artifact) = 'object' AND octet_length(artifact::text) <= 16384))
);
CREATE INDEX IF NOT EXISTS idx_file_cleanse_job_owner ON nexent.file_cleanse_job_t (tenant_id, user_id, run_id);
CREATE INDEX IF NOT EXISTS idx_file_cleanse_job_ready ON nexent.file_cleanse_job_t (tenant_id, status, lease_until);
COMMENT ON TABLE nexent.file_cleanse_job_t IS 'Management-owned authorized cleansing jobs and fenced execution attempts.';
COMMENT ON COLUMN nexent.file_cleanse_job_t.id IS 'Technical cleansing job primary key.';
COMMENT ON COLUMN nexent.file_cleanse_job_t.job_id IS 'Stable public idempotent cleansing job identifier.';
COMMENT ON COLUMN nexent.file_cleanse_job_t.tenant_id IS 'Tenant owning the authorized cleansing request.';
COMMENT ON COLUMN nexent.file_cleanse_job_t.user_id IS 'User owning the request and its inspect/cancel access.';
COMMENT ON COLUMN nexent.file_cleanse_job_t.run_id IS 'Authorized AgentOS run requiring the source file.';
COMMENT ON COLUMN nexent.file_cleanse_job_t.request_hash IS 'SHA256 of the canonical FileCleanseRequest payload.';
COMMENT ON COLUMN nexent.file_cleanse_job_t.request_payload IS 'Validated FileCleanseRequest only; no credentials or raw file bytes.';
COMMENT ON COLUMN nexent.file_cleanse_job_t.parser_version IS 'Pinned parser build required when executing this job.';
COMMENT ON COLUMN nexent.file_cleanse_job_t.status IS 'queued/running/completed/failed/cancelled lifecycle state.';
COMMENT ON COLUMN nexent.file_cleanse_job_t.reconcile_required IS 'Unknown write outcome blocks automatic retry until reconciliation.';
COMMENT ON COLUMN nexent.file_cleanse_job_t.attempt_id IS 'Per-claim fencing token, replaced on lease takeover.';
COMMENT ON COLUMN nexent.file_cleanse_job_t.owner_id IS 'Worker instance holding the current attempt lease.';
COMMENT ON COLUMN nexent.file_cleanse_job_t.lease_until IS 'UTC expiration of the current worker attempt.';
COMMENT ON COLUMN nexent.file_cleanse_job_t.artifact IS 'Confirmed ObjectReference only after successful publication.';
COMMENT ON COLUMN nexent.file_cleanse_job_t.error_code IS 'Sanitized stable terminal failure classification.';
COMMENT ON COLUMN nexent.file_cleanse_job_t.revision IS 'RecordStore optimistic concurrency revision.';
COMMENT ON COLUMN nexent.file_cleanse_job_t.create_time IS 'UTC time the job was admitted.';
COMMENT ON COLUMN nexent.file_cleanse_job_t.update_time IS 'UTC time of the latest state change.';
COMMENT ON COLUMN nexent.file_cleanse_job_t.created_by IS 'Trusted actor admitting the job.';
COMMENT ON COLUMN nexent.file_cleanse_job_t.updated_by IS 'Trusted actor performing the latest state update.';
COMMENT ON COLUMN nexent.file_cleanse_job_t.delete_flag IS 'Soft deletion marker, N active and Y deleted.';

-- Source migration: v2.9.0_011_file_cleanse_scope.sql
-- Source SHA-256: 57ab0100718501eb79697e3d83f9d3ee59a90bdede7467ab51b3730203855c2e
-- Extend existing run-scoped jobs with a disjoint knowledge-file authorization context.
BEGIN;
ALTER TABLE nexent.file_cleanse_job_t
    ADD COLUMN IF NOT EXISTS scope_kind VARCHAR(30) NOT NULL DEFAULT 'run',
    ADD COLUMN IF NOT EXISTS knowledge_id INT4,
    ADD COLUMN IF NOT EXISTS file_id VARCHAR(32),
    ADD COLUMN IF NOT EXISTS file_version INT4;
ALTER TABLE nexent.file_cleanse_job_t ALTER COLUMN run_id DROP NOT NULL;
DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conrelid = 'nexent.file_cleanse_job_t'::regclass
          AND conname = 'ck_file_cleanse_job_scope'
    ) THEN
        ALTER TABLE nexent.file_cleanse_job_t ADD CONSTRAINT ck_file_cleanse_job_scope CHECK (
            (scope_kind = 'run' AND run_id IS NOT NULL AND knowledge_id IS NULL
                AND file_id IS NULL AND file_version IS NULL)
            OR (scope_kind = 'knowledge' AND run_id IS NULL AND knowledge_id IS NOT NULL
                AND knowledge_id > 0 AND file_id IS NOT NULL AND file_id ~ '^[0-9a-f]{32}$'
                AND file_version IS NOT NULL AND file_version >= 0)
        );
    END IF;
END $$;
CREATE INDEX IF NOT EXISTS idx_file_cleanse_job_knowledge
    ON nexent.file_cleanse_job_t (tenant_id, knowledge_id, file_id, file_version);
COMMENT ON COLUMN nexent.file_cleanse_job_t.scope_kind IS 'Authorization context: run callback or knowledge file.';
COMMENT ON COLUMN nexent.file_cleanse_job_t.knowledge_id IS 'Knowledge base reference authorized by Management; knowledge scope only.';
COMMENT ON COLUMN nexent.file_cleanse_job_t.file_id IS 'Stable knowledge file identifier; knowledge scope only.';
COMMENT ON COLUMN nexent.file_cleanse_job_t.file_version IS 'Authorized knowledge file generation; knowledge scope only.';
COMMENT ON COLUMN nexent.file_cleanse_job_t.request_hash IS 'SHA256 of the canonical scope-specific cleansing request payload.';
COMMENT ON COLUMN nexent.file_cleanse_job_t.request_payload IS 'Validated run or knowledge cleansing request; no credentials or raw file bytes.';
COMMIT;

-- Source migration: v2.9.0_012_knowledge_cleanse_source.sql
-- Source SHA-256: bf2165e648223d648ed5960a7d086d70965f31fd3d446a092d35427a48f7fbe4
-- Keep content identity independent of the lifecycle optimistic-lock version.
BEGIN;
ALTER TABLE nexent.knowledge_file_lifecycle_t
    ADD COLUMN IF NOT EXISTS source_generation INT4 NOT NULL DEFAULT 0,
    ADD COLUMN IF NOT EXISTS source_space VARCHAR(64),
    ADD COLUMN IF NOT EXISTS source_key VARCHAR(1024),
    ADD COLUMN IF NOT EXISTS source_revision VARCHAR(128),
    ADD COLUMN IF NOT EXISTS source_sha256 VARCHAR(64);
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint
        WHERE conrelid='nexent.knowledge_file_lifecycle_t'::regclass
          AND conname='ck_knowledge_file_cleanse_source') THEN
        ALTER TABLE nexent.knowledge_file_lifecycle_t ADD CONSTRAINT ck_knowledge_file_cleanse_source CHECK (
            source_generation >= 0 AND (
                (source_space IS NULL AND source_key IS NULL AND source_revision IS NULL AND source_sha256 IS NULL)
                OR (source_space IS NOT NULL AND source_key IS NOT NULL AND source_revision IS NOT NULL AND source_sha256 IS NOT NULL
                    AND source_space ~ '^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$'
                    AND length(source_key) > 0 AND length(source_revision) > 0
                    AND source_sha256 ~ '^[0-9a-f]{64}$')
            )
        );
    END IF;
END $$;
COMMENT ON COLUMN nexent.knowledge_file_lifecycle_t.source_generation IS 'Content generation independent of lifecycle CAS version; changes only with source replacement.';
COMMENT ON COLUMN nexent.knowledge_file_lifecycle_t.source_space IS 'Authorized logical source space; null until source is pinned.';
COMMENT ON COLUMN nexent.knowledge_file_lifecycle_t.source_key IS 'Authorized logical source key; null until source is pinned.';
COMMENT ON COLUMN nexent.knowledge_file_lifecycle_t.source_revision IS 'Immutable source object revision; not a content checksum.';
COMMENT ON COLUMN nexent.knowledge_file_lifecycle_t.source_sha256 IS 'Independent SHA256 of source bytes; null until source is pinned.';
COMMIT;

-- Source migration: v2.9.0_013_knowledge_source_intent.sql
-- Source SHA-256: 8cfcae6871581390dfd3f4fb2ef52209ad6bc78d83b0e24fffd10edb03344b6c
BEGIN;
ALTER TABLE nexent.knowledge_file_lifecycle_t ADD COLUMN IF NOT EXISTS source_upload_sha256 VARCHAR(64);
COMMENT ON COLUMN nexent.knowledge_file_lifecycle_t.source_upload_sha256 IS 'Expected source SHA256 persisted before upload; null for legacy intents.';
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conrelid='nexent.knowledge_file_lifecycle_t'::regclass
        AND conname='ck_knowledge_source_upload_intent') THEN
        ALTER TABLE nexent.knowledge_file_lifecycle_t ADD CONSTRAINT ck_knowledge_source_upload_intent CHECK (
            (source_upload_sha256 IS NULL OR source_upload_sha256 ~ '^[0-9a-f]{64}$')
            AND (stage IS DISTINCT FROM 'SOURCE_UPLOAD' OR
                (source_upload_sha256 IS NOT NULL AND file_size IS NOT NULL AND file_size >= 0))
        );
    END IF;
END $$;
COMMIT;

-- Source migration: v2.9.0_014_source_reconciliation.sql
-- Source SHA-256: 4ab6a6c68f70247e16f0038d24a46f3f0ea64e8548a562c25a8b27ba3bcdda68
BEGIN;
ALTER TABLE nexent.knowledge_file_lifecycle_t
    ADD COLUMN IF NOT EXISTS source_upload_started_at TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS source_reconcile_after TIMESTAMPTZ;
-- New SOURCE_UPLOAD audit writes are UTC naive timestamps from RecordStore.
-- Taking their latest update delays recovery conservatively; no legacy upload is guessed.
UPDATE nexent.knowledge_file_lifecycle_t
SET source_upload_started_at = update_time AT TIME ZONE 'UTC'
WHERE stage='SOURCE_UPLOAD' AND source_upload_sha256 IS NOT NULL
    AND source_upload_started_at IS NULL AND update_time IS NOT NULL;
COMMENT ON COLUMN nexent.knowledge_file_lifecycle_t.source_upload_started_at IS 'UTC start of the durable source upload intent, independent of legacy audit timezone.';
COMMENT ON COLUMN nexent.knowledge_file_lifecycle_t.source_reconcile_after IS 'UTC earliest next source reconciliation attempt; null means immediately eligible.';
CREATE INDEX IF NOT EXISTS idx_knowledge_source_reconcile
ON nexent.knowledge_file_lifecycle_t (upload_owner_service, source_reconcile_after, source_upload_started_at)
WHERE delete_flag='N' AND status='UPLOADING' AND stage='SOURCE_UPLOAD';
COMMIT;

-- Source migration: v2.9.0_015_storage_ledger_revision.sql
-- Source SHA-256: de5e19e12000093075af4743e904163f793187967c5f89af444e723f689b318f
BEGIN;
ALTER TABLE nexent.knowledge_storage_object_t
    ADD COLUMN IF NOT EXISTS version INT4 NOT NULL DEFAULT 0;
COMMENT ON COLUMN nexent.knowledge_storage_object_t.version IS 'Optimistic revision for StorageInterface ledger writes; legacy rows start at zero.';
DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conrelid = 'nexent.knowledge_storage_object_t'::regclass
            AND conname = 'ck_knowledge_storage_object_version'
    ) THEN
        ALTER TABLE nexent.knowledge_storage_object_t
            ADD CONSTRAINT ck_knowledge_storage_object_version CHECK (version >= 0);
    END IF;
END $$;
COMMIT;

-- Source migration: v2.9.0_016_source_finalization_scan.sql
-- Source SHA-256: cf2485cd66838f00fb489eea5b5181f7c99416d44275f9541b78d88830a11106
BEGIN;
CREATE INDEX IF NOT EXISTS idx_knowledge_source_finalize
ON nexent.knowledge_file_lifecycle_t (upload_owner_service, source_upload_started_at, source_reconcile_after)
WHERE delete_flag='N' AND status='UPLOADING'
    AND stage IN ('SOURCE_UPLOAD', 'SOURCE_CONFIRMED', 'SOURCE_ACCOUNTED');
COMMIT;

-- Source migration: v2.9.0_017_runtime_knowledge_jobs.sql
-- Source SHA-256: 4954f11ea026e0753ca97ca4cca541affe5f4bda318bd171a64f622bbc3245a4

-- Runtime-owned KB jobs and file visibility; existing Management rows are not modified.

CREATE SCHEMA IF NOT EXISTS nexent;

CREATE TABLE IF NOT EXISTS nexent.runtime_knowledge_job_t (
	job_id VARCHAR(32) NOT NULL,
	tenant_id VARCHAR(100) NOT NULL,
	user_id VARCHAR(100) NOT NULL,
	knowledge_id INTEGER NOT NULL,
	file_id VARCHAR(32) NOT NULL,
	file_version INTEGER NOT NULL,
	operation VARCHAR(30) NOT NULL,
	request_hash VARCHAR(64) NOT NULL,
	request_payload JSONB NOT NULL,
	status VARCHAR(30) NOT NULL,
	owner_id VARCHAR(100),
	attempt_id VARCHAR(32),
	lease_until TIMESTAMP WITH TIME ZONE,
	write_started BOOLEAN NOT NULL,
	writer_ended BOOLEAN NOT NULL,
	reconcile_required BOOLEAN NOT NULL,
	chunk_count INTEGER,
	error_code VARCHAR(128),
	physical_cleanup_complete BOOLEAN NOT NULL,
	revision INTEGER DEFAULT '1' NOT NULL,
	create_time TIMESTAMP WITHOUT TIME ZONE DEFAULT now() NOT NULL,
	update_time TIMESTAMP WITHOUT TIME ZONE DEFAULT now() NOT NULL,
	created_by VARCHAR(100) NOT NULL,
	updated_by VARCHAR(100) NOT NULL,
	delete_flag VARCHAR(1) DEFAULT 'N' NOT NULL,
	PRIMARY KEY (job_id),
	CONSTRAINT ck_runtime_knowledge_job_t_identity CHECK (revision > 0 AND knowledge_id > 0),
	CONSTRAINT ck_runtime_knowledge_job_operation CHECK (file_version >= 0 AND operation IN ('upload', 'delete')),
	CONSTRAINT ck_runtime_knowledge_job_status CHECK (status IN ('queued', 'running', 'completed', 'failed', 'cancelled', 'cleanup_pending', 'deleted')),
	CONSTRAINT ck_runtime_knowledge_job_owner CHECK (status <> 'running' OR (owner_id IS NOT NULL AND attempt_id IS NOT NULL AND lease_until IS NOT NULL)),
	CONSTRAINT ck_runtime_knowledge_job_writer CHECK (writer_ended OR (write_started AND reconcile_required)),
	CONSTRAINT ck_runtime_knowledge_job_chunks CHECK (chunk_count IS NULL OR chunk_count >= 0),
	CONSTRAINT ck_runtime_knowledge_job_cleanup CHECK (NOT physical_cleanup_complete OR (operation = 'delete' AND status = 'deleted')),
	CONSTRAINT ck_runtime_knowledge_job_payload CHECK (jsonb_typeof(request_payload) = 'object' AND octet_length(request_payload::text) <= 16384)
);

CREATE INDEX IF NOT EXISTS idx_runtime_knowledge_job_file ON nexent.runtime_knowledge_job_t (tenant_id, knowledge_id, file_id, file_version);

CREATE INDEX IF NOT EXISTS idx_runtime_knowledge_job_ready ON nexent.runtime_knowledge_job_t (tenant_id, status, lease_until);

COMMENT ON TABLE nexent.runtime_knowledge_job_t IS 'Runtime KB execution and deletion requests with durable writer fencing.';

COMMENT ON COLUMN nexent.runtime_knowledge_job_t.job_id IS 'Deterministic UUID technical identifier for one authorized idempotent request.';

COMMENT ON COLUMN nexent.runtime_knowledge_job_t.tenant_id IS 'Tenant owning the KB request.';

COMMENT ON COLUMN nexent.runtime_knowledge_job_t.user_id IS 'User holding inspect and execution ownership of this request.';

COMMENT ON COLUMN nexent.runtime_knowledge_job_t.knowledge_id IS 'Logical knowledge resource reference, validated by Runtime authorization.';

COMMENT ON COLUMN nexent.runtime_knowledge_job_t.file_id IS 'Stable file reference authorized for the knowledge resource.';

COMMENT ON COLUMN nexent.runtime_knowledge_job_t.file_version IS 'Authorized file generation affected by this request.';

COMMENT ON COLUMN nexent.runtime_knowledge_job_t.operation IS 'Upload execution or deletion cleanup operation.';

COMMENT ON COLUMN nexent.runtime_knowledge_job_t.request_hash IS 'SHA256 of the canonical strict operation payload.';

COMMENT ON COLUMN nexent.runtime_knowledge_job_t.request_payload IS 'Strict upload or delete DTO, at most 16 KiB, without credentials or document bytes.';

COMMENT ON COLUMN nexent.runtime_knowledge_job_t.status IS 'Queued, running, completed, failed, cancelled, cleanup_pending or deleted outcome.';

COMMENT ON COLUMN nexent.runtime_knowledge_job_t.owner_id IS 'Runtime instance currently owning this execution attempt.';

COMMENT ON COLUMN nexent.runtime_knowledge_job_t.attempt_id IS 'Unique fencing token used as vector generation by the current attempt.';

COMMENT ON COLUMN nexent.runtime_knowledge_job_t.lease_until IS 'UTC deadline of the current owner''s execution lease.';

COMMENT ON COLUMN nexent.runtime_knowledge_job_t.write_started IS 'Execution intent committed before model or vector side effects begin.';

COMMENT ON COLUMN nexent.runtime_knowledge_job_t.writer_ended IS 'Explicit confirmation that no model or storage request from this attempt can write later.';

COMMENT ON COLUMN nexent.runtime_knowledge_job_t.reconcile_required IS 'Unconfirmed execution or write outcome forbids automatic replay.';

COMMENT ON COLUMN nexent.runtime_knowledge_job_t.chunk_count IS 'Number of confirmed chunks published by a completed upload.';

COMMENT ON COLUMN nexent.runtime_knowledge_job_t.error_code IS 'Stable sanitized execution failure code without provider details.';

COMMENT ON COLUMN nexent.runtime_knowledge_job_t.physical_cleanup_complete IS 'Delete request has confirmed physical absence after all covered writers ended.';

COMMENT ON COLUMN nexent.runtime_knowledge_job_t.revision IS 'RecordStore optimistic concurrency revision.';

COMMENT ON COLUMN nexent.runtime_knowledge_job_t.create_time IS 'UTC admission time of this Runtime record.';

COMMENT ON COLUMN nexent.runtime_knowledge_job_t.update_time IS 'UTC time of the latest Runtime lifecycle update.';

COMMENT ON COLUMN nexent.runtime_knowledge_job_t.created_by IS 'Trusted actor creating the Runtime record.';

COMMENT ON COLUMN nexent.runtime_knowledge_job_t.updated_by IS 'Trusted actor performing the latest lifecycle update.';

COMMENT ON COLUMN nexent.runtime_knowledge_job_t.delete_flag IS 'Soft deletion marker, N active and Y deleted; tombstones remain active.';

CREATE TABLE IF NOT EXISTS nexent.runtime_knowledge_file_t (
	record_id VARCHAR(32) NOT NULL,
	tenant_id VARCHAR(100) NOT NULL,
	knowledge_id INTEGER NOT NULL,
	file_id VARCHAR(32) NOT NULL,
	latest_version INTEGER NOT NULL,
	active_job_id VARCHAR(32),
	visible_job_id VARCHAR(32),
	visible_version INTEGER,
	visible_generation VARCHAR(32),
	tombstone_version INTEGER NOT NULL,
	revision INTEGER DEFAULT '1' NOT NULL,
	create_time TIMESTAMP WITHOUT TIME ZONE DEFAULT now() NOT NULL,
	update_time TIMESTAMP WITHOUT TIME ZONE DEFAULT now() NOT NULL,
	created_by VARCHAR(100) NOT NULL,
	updated_by VARCHAR(100) NOT NULL,
	delete_flag VARCHAR(1) DEFAULT 'N' NOT NULL,
	PRIMARY KEY (record_id),
	CONSTRAINT ck_runtime_knowledge_file_t_identity CHECK (revision > 0 AND knowledge_id > 0),
	CONSTRAINT ck_runtime_knowledge_file_version CHECK (latest_version >= -1 AND tombstone_version >= -1),
	CONSTRAINT ck_runtime_knowledge_file_visibility CHECK ((visible_job_id IS NULL AND visible_version IS NULL AND visible_generation IS NULL) OR (visible_job_id IS NOT NULL AND visible_version IS NOT NULL AND visible_generation IS NOT NULL AND visible_version > tombstone_version))
);

CREATE INDEX IF NOT EXISTS idx_runtime_knowledge_file_scope ON nexent.runtime_knowledge_file_t (tenant_id, knowledge_id, file_id);

COMMENT ON TABLE nexent.runtime_knowledge_file_t IS 'Authoritative Runtime KB file visibility and deletion high-water mark.';

COMMENT ON COLUMN nexent.runtime_knowledge_file_t.record_id IS 'Deterministic UUID technical identifier derived from tenant, knowledge and file.';

COMMENT ON COLUMN nexent.runtime_knowledge_file_t.tenant_id IS 'Tenant owning the file visibility record.';

COMMENT ON COLUMN nexent.runtime_knowledge_file_t.knowledge_id IS 'Logical authorized knowledge resource reference.';

COMMENT ON COLUMN nexent.runtime_knowledge_file_t.file_id IS 'Stable authorized file reference.';

COMMENT ON COLUMN nexent.runtime_knowledge_file_t.latest_version IS 'Highest admitted upload version, or -1 before the first upload.';

COMMENT ON COLUMN nexent.runtime_knowledge_file_t.active_job_id IS 'Current upload request allowed to begin execution or publish visibility.';

COMMENT ON COLUMN nexent.runtime_knowledge_file_t.visible_job_id IS 'Completed upload request providing the authoritative visible generation.';

COMMENT ON COLUMN nexent.runtime_knowledge_file_t.visible_version IS 'Published file version; null while no version is visible.';

COMMENT ON COLUMN nexent.runtime_knowledge_file_t.visible_generation IS 'Attempt token required on returned vectors for the visible version.';

COMMENT ON COLUMN nexent.runtime_knowledge_file_t.tombstone_version IS 'Deletion high-water mark; versions at or below it cannot publish again.';

COMMENT ON COLUMN nexent.runtime_knowledge_file_t.revision IS 'RecordStore CAS serialization revision for file lifecycle decisions.';

COMMENT ON COLUMN nexent.runtime_knowledge_file_t.create_time IS 'UTC admission time of this Runtime record.';

COMMENT ON COLUMN nexent.runtime_knowledge_file_t.update_time IS 'UTC time of the latest Runtime lifecycle update.';

COMMENT ON COLUMN nexent.runtime_knowledge_file_t.created_by IS 'Trusted actor creating the Runtime record.';

COMMENT ON COLUMN nexent.runtime_knowledge_file_t.updated_by IS 'Trusted actor performing the latest lifecycle update.';

COMMENT ON COLUMN nexent.runtime_knowledge_file_t.delete_flag IS 'Soft deletion marker, N active and Y deleted; tombstones remain active.';

-- Source migration: v2.9.0_018_knowledge_source_reference.sql
-- Source SHA-256: 0cc7a38e1d83075f4d657796e78d73aa2f426a62f478f0a6085813c81cb019a6

ALTER TABLE nexent.conversation_source_search_t
    ADD COLUMN IF NOT EXISTS knowledge_reference JSONB;

COMMENT ON COLUMN nexent.conversation_source_search_t.knowledge_reference IS
    'Validated KB file/image identities and source location, at most 16 KiB; NULL for legacy or non-KB hits';

-- Source migration: v2.9.0_019_automation_confirmation_receipt.sql
-- Source SHA-256: 3c1e5cd82cdd0a8a685aace57d609c876825339e06549efd2beda82c371afe95

ALTER TABLE nexent.agent_automation_proposal_t
    ADD COLUMN IF NOT EXISTS confirmed_task_id BIGINT;

COMMENT ON COLUMN nexent.agent_automation_proposal_t.confirmed_task_id
    IS 'Task created when this proposal was accepted';

CREATE INDEX IF NOT EXISTS idx_agent_automation_proposal_conversation
    ON nexent.agent_automation_proposal_t (tenant_id, user_id, conversation_id, proposal_id DESC)
    WHERE delete_flag = 'N';

-- Find the latest active message at a conversation position without scanning message history.
CREATE INDEX IF NOT EXISTS idx_conversation_message_position
    ON nexent.conversation_message_t (conversation_id, message_index, message_id DESC)
    WHERE delete_flag = 'N';

-- Source migration: v2.9.0_019_knowledge_ingestion_intent.sql
-- Source SHA-256: 1f4d0607deb260d072ae24008730920b12dea02fc2e3d9d7875017ab37c84d3c

ALTER TABLE nexent.knowledge_file_lifecycle_t
    ADD COLUMN IF NOT EXISTS ingestion_request JSONB;

COMMENT ON COLUMN nexent.knowledge_file_lifecycle_t.ingestion_request IS
    'Validated Management ingestion intent snapshot, at most 16 KiB; NULL for legacy or unadmitted files.';

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conrelid = 'nexent.knowledge_file_lifecycle_t'::regclass
          AND conname = 'ck_knowledge_ingestion_request'
    ) THEN
        ALTER TABLE nexent.knowledge_file_lifecycle_t
            ADD CONSTRAINT ck_knowledge_ingestion_request CHECK (
                ingestion_request IS NULL OR (
                    jsonb_typeof(ingestion_request) = 'object'
                    AND octet_length(ingestion_request::text) <= 16384
                )
            );
    END IF;
END $$;

CREATE INDEX IF NOT EXISTS idx_knowledge_ingestion_pending
    ON nexent.knowledge_file_lifecycle_t (update_time, file_id)
    WHERE delete_flag = 'N' AND ingestion_request IS NOT NULL
      AND status IN ('UPLOADED', 'PROCESSING', 'FORWARDING');

-- Source migration: v2.9.0_020_knowledge_local_source_alias.sql
-- Source SHA-256: 7743d562f5bfe9de329c8622211811479e519e703e887beacc7716f3ae5951a8

ALTER TABLE nexent.knowledge_file_lifecycle_t
    ADD COLUMN IF NOT EXISTS local_source_path VARCHAR(2048);

COMMENT ON COLUMN nexent.knowledge_file_lifecycle_t.local_source_path IS
    'Management-owned local upload alias; never forwarded to Runtime.';

CREATE INDEX IF NOT EXISTS idx_knowledge_file_local_source
    ON nexent.knowledge_file_lifecycle_t (tenant_id, knowledge_id, local_source_path)
    WHERE delete_flag = 'N' AND local_source_path IS NOT NULL;

-- Source migration: v2.9.0_020_retire_obsolete_skill_listings.sql
-- Source SHA-256: 37506216f70a95ca4548761da9449530056e05afa78d4aade20fd36a63858b84

-- Keep the newest reusable listing for a live Skill. Preserve retired snapshots for audit.
WITH inactive_listings AS (
    SELECT listing.skill_repository_id,
           skill.skill_id IS NOT NULL AS source_active,
           row_number() OVER (
               PARTITION BY listing.publisher_tenant_id, listing.skill_id
               ORDER BY listing.update_time DESC NULLS LAST, listing.skill_repository_id DESC
           ) AS reuse_rank
    FROM nexent.ag_skill_repository_t AS listing
    LEFT JOIN nexent.ag_skill_info_t AS skill
        ON skill.skill_id = listing.skill_id AND skill.delete_flag = 'N'
    WHERE listing.status = 'not_shared' AND listing.delete_flag = 'N'
)
UPDATE nexent.ag_skill_repository_t AS listing
SET delete_flag = 'Y', update_time = CURRENT_TIMESTAMP, updated_by = 'system'
FROM inactive_listings AS inactive
WHERE listing.skill_repository_id = inactive.skill_repository_id
    AND (NOT inactive.source_active OR inactive.reuse_rank > 1);

-- Retire pending listings whose source Skill was deleted or no longer exists.
UPDATE nexent.ag_skill_repository_t AS listing
SET delete_flag = 'Y',
    update_time = CURRENT_TIMESTAMP,
    updated_by = 'system'
WHERE listing.status = 'pending_review'
    AND listing.delete_flag = 'N'
    AND NOT EXISTS (
        SELECT 1
        FROM nexent.ag_skill_info_t AS skill
        WHERE skill.skill_id = listing.skill_id AND skill.delete_flag = 'N'
    );

-- Consolidation compatibility: record this completed stage before later sections run.
INSERT INTO nexent.schema_migrations (migration_id, checksum, status, source_file)
VALUES ('__once_obsolete_skill_listings_retired_v1', 'one-shot-v1', 'applied',
        'v2.10.0_merged_migrations.sql')
ON CONFLICT (migration_id) DO NOTHING;

-- Source migration: v2.9.0_021_local_source_staging.sql
-- Source SHA-256: e9e3585b10f2b47d8e0c09ebc3b3663ea7754aa62f24f2620977159d83e28b12

CREATE TABLE IF NOT EXISTS nexent.knowledge_local_source_t (
    stage_id VARCHAR(32) PRIMARY KEY,
    tenant_id VARCHAR(100) NOT NULL,
    local_source_path VARCHAR(2048) NOT NULL,
    original_filename VARCHAR(1024) NOT NULL,
    file_size BIGINT NOT NULL,
    source_sha256 VARCHAR(64) NOT NULL,
    state VARCHAR(30) NOT NULL,
    knowledge_id BIGINT,
    bound_file_id VARCHAR(32),
    version INTEGER NOT NULL DEFAULT 1,
    create_time TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT now(),
    update_time TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT now(),
    created_by VARCHAR(100) NOT NULL,
    updated_by VARCHAR(100) NOT NULL,
    delete_flag VARCHAR(1) NOT NULL DEFAULT 'N',
    CONSTRAINT ck_local_source_state CHECK (state IN ('UPLOADING', 'READY', 'BINDING', 'BOUND')),
    CONSTRAINT ck_local_source_size CHECK (file_size >= 0)
);

COMMENT ON COLUMN nexent.knowledge_local_source_t.stage_id IS 'Random local upload identity before KB binding.';
COMMENT ON COLUMN nexent.knowledge_local_source_t.tenant_id IS 'Tenant owning the unbound local upload.';
COMMENT ON COLUMN nexent.knowledge_local_source_t.local_source_path IS 'Exact Management-owned local upload alias.';
COMMENT ON COLUMN nexent.knowledge_local_source_t.original_filename IS 'Original basename returned to the upload caller.';
COMMENT ON COLUMN nexent.knowledge_local_source_t.file_size IS 'Expected local source size in bytes.';
COMMENT ON COLUMN nexent.knowledge_local_source_t.source_sha256 IS 'SHA256 of the original local source bytes.';
COMMENT ON COLUMN nexent.knowledge_local_source_t.state IS 'Publication and single-target binding state.';
COMMENT ON COLUMN nexent.knowledge_local_source_t.knowledge_id IS 'Authorized target KB; null before binding.';
COMMENT ON COLUMN nexent.knowledge_local_source_t.bound_file_id IS 'Fixed target lifecycle ID; null before binding.';
COMMENT ON COLUMN nexent.knowledge_local_source_t.version IS 'Revision used for compare-and-set updates.';
COMMENT ON COLUMN nexent.knowledge_local_source_t.created_by IS 'User owning and permitted to consume the staged upload.';
COMMENT ON COLUMN nexent.knowledge_local_source_t.updated_by IS 'Actor responsible for the latest staging change.';
COMMENT ON COLUMN nexent.knowledge_local_source_t.create_time IS 'UTC time when the staging record was created.';
COMMENT ON COLUMN nexent.knowledge_local_source_t.update_time IS 'UTC time when the staging record was last changed.';
COMMENT ON COLUMN nexent.knowledge_local_source_t.delete_flag IS 'Active row marker N; soft-deleted row marker Y.';

CREATE INDEX IF NOT EXISTS idx_local_source_owner_path
    ON nexent.knowledge_local_source_t (tenant_id, created_by, local_source_path)
    WHERE delete_flag = 'N';

-- Source migration: v2.9.0_022_knowledge_progress_snapshot.sql
-- Source SHA-256: 0b4cf65bad5aab5fe39b2cc9bbcac66ac0c4ed7789163c145d0da3ff7d89944c

ALTER TABLE nexent.runtime_knowledge_job_t
    ADD COLUMN IF NOT EXISTS processed_chunks INTEGER,
    ADD COLUMN IF NOT EXISTS total_chunks INTEGER;
ALTER TABLE nexent.knowledge_file_lifecycle_t
    ADD COLUMN IF NOT EXISTS cleanse_status VARCHAR(30),
    ADD COLUMN IF NOT EXISTS runtime_status VARCHAR(30),
    ADD COLUMN IF NOT EXISTS processed_chunks INTEGER,
    ADD COLUMN IF NOT EXISTS total_chunks INTEGER;

COMMENT ON COLUMN nexent.runtime_knowledge_job_t.processed_chunks IS
    'Number of chunks with confirmed vector writes in this attempt; NULL when unknown.';
COMMENT ON COLUMN nexent.runtime_knowledge_job_t.total_chunks IS
    'Fixed chunk count after Runtime prepares text and image inputs; NULL before preparation.';
COMMENT ON COLUMN nexent.knowledge_file_lifecycle_t.cleanse_status IS
    'Last confirmed Management cleansing child state; NULL before observation or for legacy rows.';
COMMENT ON COLUMN nexent.knowledge_file_lifecycle_t.runtime_status IS
    'Last confirmed AgentOS Runtime child state; NULL before observation or for legacy rows.';
COMMENT ON COLUMN nexent.knowledge_file_lifecycle_t.processed_chunks IS
    'Last confirmed Runtime vector-write count for the current file attempt; NULL when unknown.';
COMMENT ON COLUMN nexent.knowledge_file_lifecycle_t.total_chunks IS
    'Fixed Runtime chunk total for the current file attempt; NULL when unknown.';

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint
                   WHERE conrelid = 'nexent.runtime_knowledge_job_t'::regclass
                     AND conname = 'ck_runtime_knowledge_progress') THEN
        ALTER TABLE nexent.runtime_knowledge_job_t ADD CONSTRAINT ck_runtime_knowledge_progress CHECK (
            (processed_chunks IS NULL OR processed_chunks >= 0)
            AND (total_chunks IS NULL OR total_chunks >= 0)
            AND (processed_chunks IS NULL OR total_chunks IS NULL OR processed_chunks <= total_chunks)
        );
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint
                   WHERE conrelid = 'nexent.knowledge_file_lifecycle_t'::regclass
                     AND conname = 'ck_knowledge_file_progress') THEN
        ALTER TABLE nexent.knowledge_file_lifecycle_t ADD CONSTRAINT ck_knowledge_file_progress CHECK (
            (processed_chunks IS NULL OR processed_chunks >= 0)
            AND (total_chunks IS NULL OR total_chunks >= 0)
            AND (processed_chunks IS NULL OR total_chunks IS NULL OR processed_chunks <= total_chunks)
        );
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint
                   WHERE conrelid = 'nexent.knowledge_file_lifecycle_t'::regclass
                     AND conname = 'ck_knowledge_file_child_status') THEN
        ALTER TABLE nexent.knowledge_file_lifecycle_t ADD CONSTRAINT ck_knowledge_file_child_status CHECK (
            (cleanse_status IS NULL OR cleanse_status IN ('queued','running','completed','failed','cancelled'))
            AND (runtime_status IS NULL OR runtime_status IN ('queued','running','completed','failed','cancelled','deleted','cleanup_pending'))
        );
    END IF;
END $$;

-- Source migration: v2.9.0_023_knowledge_deletion_intent.sql
-- Source SHA-256: eb91c3b8da3e9879c776dc3006977576775078ec1e9ed9b203a5cbcc3efa33a5
-- Persist deletion ownership before any Runtime or source cleanup side effect.
ALTER TABLE nexent.knowledge_file_lifecycle_t
    ADD COLUMN IF NOT EXISTS deletion_request JSONB;

COMMENT ON COLUMN nexent.knowledge_file_lifecycle_t.deletion_request IS
    'Immutable Management deletion intent with actor, scope, file generation and source snapshot, at most 16 KiB; NULL before admission or for legacy rows.';

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conrelid = 'nexent.knowledge_file_lifecycle_t'::regclass
          AND conname = 'ck_knowledge_deletion_request'
    ) THEN
        ALTER TABLE nexent.knowledge_file_lifecycle_t
            ADD CONSTRAINT ck_knowledge_deletion_request CHECK (
                deletion_request IS NULL OR (
                    jsonb_typeof(deletion_request) = 'object'
                    AND octet_length(deletion_request::text) <= 16384
                )
            );
    END IF;
END $$;

-- Source migration: v2.9.0_024_cleanse_execution_end.sql
-- Source SHA-256: 6b2a84aa5de1c7285220a3029e157d31ed70c4c5041feca4ed3e5c6bfe9f78e1
-- Existing rows retain unknown execution ownership until explicitly confirmed.
ALTER TABLE nexent.file_cleanse_job_t
    ADD COLUMN IF NOT EXISTS execution_ended BOOLEAN;
ALTER TABLE nexent.file_cleanse_job_t
    ALTER COLUMN execution_ended SET DEFAULT TRUE;
COMMENT ON COLUMN nexent.file_cleanse_job_t.execution_ended IS
    'Confirmed local parser execution and process group have ended; NULL for legacy unknown, independent of object write certainty.';

-- Source migration: v2.9.0_025_deletion_results.sql
-- Source SHA-256: 9a74224c12e14935488877735e49f1916d22ce18b998f0f2df9b87773216e91a
-- Preserve unknown historical counts; only confirmed Runtime results populate this field.
ALTER TABLE nexent.knowledge_file_lifecycle_t
    ADD COLUMN IF NOT EXISTS deleted_vector_count INTEGER;
COMMENT ON COLUMN nexent.knowledge_file_lifecycle_t.deleted_vector_count IS
    'Runtime-confirmed removed vector records for full deletion; NULL for unconfirmed or source-only operations.';
DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conrelid = 'nexent.knowledge_file_lifecycle_t'::regclass
          AND conname = 'ck_knowledge_file_deleted_vector_count'
    ) THEN
        ALTER TABLE nexent.knowledge_file_lifecycle_t
            ADD CONSTRAINT ck_knowledge_file_deleted_vector_count CHECK (deleted_vector_count >= 0);
    END IF;
END $$;

-- The existing KB model has no revision; the finite SI metadata mapping requires one.
ALTER TABLE nexent.knowledge_record_t
    ADD COLUMN IF NOT EXISTS version INTEGER NOT NULL DEFAULT 0;
COMMENT ON COLUMN nexent.knowledge_record_t.version IS
    'Revision for StorageInterface knowledge metadata updates; existing ORM response models do not expose this field.';
DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conrelid = 'nexent.knowledge_record_t'::regclass
          AND conname = 'ck_knowledge_record_version'
    ) THEN
        ALTER TABLE nexent.knowledge_record_t
            ADD CONSTRAINT ck_knowledge_record_version CHECK (version >= 0);
    END IF;
END $$;

-- Source migration: v2.9.0_026_knowledge_deletion_admission.sql
-- Source SHA-256: a35365b98838527c8f8144a6e60fd040cd506eb1beff3ab003cbea600e3e592c
-- Serialize deletion admission against new uploads using the existing KB revision.
ALTER TABLE nexent.knowledge_record_t ADD COLUMN IF NOT EXISTS deletion_request JSONB;
COMMENT ON COLUMN nexent.knowledge_record_t.deletion_request IS
    'Management-owned KB deletion snapshot with schema_version, knowledge_id, index_name and user_id; NULL before deletion admission.';
DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conrelid = 'nexent.knowledge_record_t'::regclass
          AND conname = 'ck_knowledge_deletion_request'
    ) THEN
        ALTER TABLE nexent.knowledge_record_t ADD CONSTRAINT ck_knowledge_deletion_request CHECK (
            deletion_request IS NULL OR (
                jsonb_typeof(deletion_request) = 'object'
                AND octet_length(deletion_request::text) <= 4096
            )
        );
    END IF;
END $$;

-- Source migration: v2.9.0_027_runtime_knowledge_base_deletion.sql
-- Source SHA-256: 0089433ecc1baec8a943e54ba95f02f23597466727a3500410c56c604f50dc25
CREATE TABLE IF NOT EXISTS nexent.runtime_knowledge_base_deletion_t (
    job_id VARCHAR(32) PRIMARY KEY,
    tenant_id VARCHAR(100) NOT NULL,
    user_id VARCHAR(100) NOT NULL,
    knowledge_id INTEGER NOT NULL,
    collection VARCHAR(100) NOT NULL,
    status VARCHAR(30) NOT NULL,
    revision INTEGER NOT NULL,
    create_time TIMESTAMP WITHOUT TIME ZONE NOT NULL,
    update_time TIMESTAMP WITHOUT TIME ZONE NOT NULL,
    created_by VARCHAR(100) NOT NULL,
    updated_by VARCHAR(100) NOT NULL,
    delete_flag VARCHAR(1) NOT NULL DEFAULT 'N',
    CONSTRAINT ck_runtime_kb_deletion_state CHECK (
        revision > 0 AND knowledge_id > 0 AND status IN ('deleting', 'deleted')
    )
);
COMMENT ON TABLE nexent.runtime_knowledge_base_deletion_t IS 'Runtime-owned one-shot physical KB collection deletion receipts; no queue or automatic retries.';
COMMENT ON COLUMN nexent.runtime_knowledge_base_deletion_t.job_id IS 'Stable UUID for one actor-scoped KB deletion request.';
COMMENT ON COLUMN nexent.runtime_knowledge_base_deletion_t.tenant_id IS 'Tenant owning the exclusive collection.';
COMMENT ON COLUMN nexent.runtime_knowledge_base_deletion_t.user_id IS 'Original authorized KB deletion actor.';
COMMENT ON COLUMN nexent.runtime_knowledge_base_deletion_t.knowledge_id IS 'Management knowledge resource reference.';
COMMENT ON COLUMN nexent.runtime_knowledge_base_deletion_t.collection IS 'Authorized logical collection; never a physical index name.';
COMMENT ON COLUMN nexent.runtime_knowledge_base_deletion_t.status IS 'Deleting reserves one write; deleted confirms physical absence.';
COMMENT ON COLUMN nexent.runtime_knowledge_base_deletion_t.revision IS 'StorageInterface optimistic concurrency revision.';
COMMENT ON COLUMN nexent.runtime_knowledge_base_deletion_t.create_time IS 'UTC time deletion ownership was reserved.';
COMMENT ON COLUMN nexent.runtime_knowledge_base_deletion_t.update_time IS 'UTC time of the latest cleanup observation.';
COMMENT ON COLUMN nexent.runtime_knowledge_base_deletion_t.created_by IS 'Trusted actor reserving collection deletion.';
COMMENT ON COLUMN nexent.runtime_knowledge_base_deletion_t.updated_by IS 'Trusted actor confirming collection cleanup.';
COMMENT ON COLUMN nexent.runtime_knowledge_base_deletion_t.delete_flag IS 'Soft deletion marker; active receipts remain N.';

-- Source migration: v2.9.0_028_knowledge_cleanse_artifact_prefix.sql
-- Source SHA-256: e12fa3e2d6003807471cef1be37516a6d142af6bb7ca9902090d62952b630ca9
ALTER TABLE nexent.file_cleanse_job_t ADD COLUMN IF NOT EXISTS artifact_prefix VARCHAR(128);
DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conrelid = 'nexent.file_cleanse_job_t'::regclass
          AND conname = 'ck_file_cleanse_artifact_prefix'
    ) THEN
        ALTER TABLE nexent.file_cleanse_job_t ADD CONSTRAINT ck_file_cleanse_artifact_prefix CHECK (
            artifact_prefix IS NULL OR artifact_prefix ~
            '^(run-cleanse/(debug-)?[0-9a-f]{32}/[0-9a-f]{32}/|knowledge-cleanse/[1-9][0-9]{0,9}/[0-9a-f]{32}/(0|[1-9][0-9]{0,9})/[0-9a-f]{32}/)$'
        );
    END IF;
END;
$$;
COMMENT ON COLUMN nexent.file_cleanse_job_t.artifact_prefix IS
'Attested private output directory fixed before parser side effects; NULL means historical ownership is unknown.';
COMMENT ON COLUMN nexent.file_cleanse_job_t.status IS
'queued/running/completed/failed/cancelled/released lifecycle state; released confirms private artifacts are absent.';

-- Source migration: v2.9.0_029_knowledge_summary_schedule.sql
-- Source SHA-256: 589d4b59e5b04620f4584908e38138168f55ac05e000395f8d991de4a0dff382
ALTER TABLE nexent.knowledge_record_t ADD COLUMN IF NOT EXISTS summary_schedule JSONB;
DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conrelid = 'nexent.knowledge_record_t'::regclass
          AND conname = 'ck_knowledge_summary_schedule'
    ) THEN
        ALTER TABLE nexent.knowledge_record_t ADD CONSTRAINT ck_knowledge_summary_schedule CHECK (
            summary_schedule IS NULL OR (
                jsonb_typeof(summary_schedule) = 'object'
                AND octet_length(summary_schedule::text) <= 16384
            )
        );
    END IF;
END;
$$;
CREATE INDEX IF NOT EXISTS idx_knowledge_summary_schedule ON nexent.knowledge_record_t (knowledge_id)
    WHERE delete_flag = 'N' AND summary_frequency IS NOT NULL AND summary_schedule IS NOT NULL;
COMMENT ON COLUMN nexent.knowledge_record_t.summary_schedule IS
'Management-owned actual enabling user/configuration and last automatic summary data-version attempt; NULL retains unknown historical authorization.';
COMMENT ON INDEX nexent.idx_knowledge_summary_schedule IS
'Bounded active automatic-summary candidate paging by the existing knowledge ID; no uniqueness or identity backfill.';

-- Source migration: v2.9.0_030_runtime_chunk_mutations.sql
-- Source SHA-256: c6c1944622274a6630df43262d3d3844ed0a18a26510d412c225049cb103d109

CREATE TABLE IF NOT EXISTS nexent.runtime_knowledge_chunk_change_t (
	mutation_id VARCHAR(64) NOT NULL,
	tenant_id VARCHAR(100) NOT NULL,
	knowledge_id BIGINT NOT NULL,
	user_id VARCHAR(100) NOT NULL,
	chunk_id VARCHAR(1024) NOT NULL,
	chunk_key VARCHAR(64) NOT NULL,
	operation VARCHAR(30) NOT NULL,
	request_sha256 VARCHAR(64) NOT NULL,
	resource_revision VARCHAR(64) NOT NULL,
	file_id VARCHAR(32),
	file_version BIGINT,
	generation VARCHAR(256),
	chunk_index BIGINT,
	status VARCHAR(30) NOT NULL,
	writer_ended BOOLEAN NOT NULL,
	count_delta INTEGER,
	commit_epoch BIGINT,
	error_code VARCHAR(100),
	revision INTEGER DEFAULT '0' NOT NULL,
	create_time TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	update_time TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	created_by VARCHAR(100) NOT NULL,
	updated_by VARCHAR(100) NOT NULL,
	PRIMARY KEY (mutation_id),
	CONSTRAINT ck_chunk_change_operation CHECK (operation IN ('create','update','delete')),
	CONSTRAINT ck_chunk_change_status CHECK (status IN ('reserved','writing','completed','failed','unknown')),
	CONSTRAINT ck_chunk_change_revision CHECK (knowledge_id > 0 AND revision >= 0),
	CONSTRAINT ck_chunk_change_writing CHECK (status <> 'writing' OR NOT writer_ended),
	CONSTRAINT ck_chunk_change_ended CHECK (status NOT IN ('reserved','completed','failed') OR writer_ended),
	CONSTRAINT ck_chunk_change_file CHECK ((file_id IS NULL AND file_version IS NULL AND generation IS NULL AND chunk_index IS NULL) OR (file_id IS NOT NULL AND file_version IS NOT NULL AND file_version >= 0 AND generation IS NOT NULL AND chunk_index IS NOT NULL AND chunk_index >= 0)),
	CONSTRAINT ck_chunk_change_effect CHECK ((status = 'completed' AND count_delta IS NOT NULL AND commit_epoch IS NOT NULL AND commit_epoch > 0) OR (status <> 'completed' AND count_delta IS NULL AND commit_epoch IS NULL)),
	CONSTRAINT ck_chunk_change_delta CHECK (count_delta IS NULL OR (operation = 'create' AND count_delta IN (0,1)) OR (operation = 'update' AND count_delta = 0) OR (operation = 'delete' AND count_delta IN (-1,0)))
);

CREATE INDEX IF NOT EXISTS idx_chunk_change_active ON nexent.runtime_knowledge_chunk_change_t (tenant_id, knowledge_id, status);

CREATE INDEX IF NOT EXISTS idx_chunk_change_epoch ON nexent.runtime_knowledge_chunk_change_t (tenant_id, knowledge_id, commit_epoch);

CREATE INDEX IF NOT EXISTS idx_chunk_change_file ON nexent.runtime_knowledge_chunk_change_t (tenant_id, knowledge_id, file_id, file_version, generation);

CREATE INDEX IF NOT EXISTS idx_chunk_change_key ON nexent.runtime_knowledge_chunk_change_t (tenant_id, knowledge_id, chunk_key, status);

COMMENT ON TABLE nexent.runtime_knowledge_chunk_change_t IS 'Runtime chunk mutation receipts; hashes and scalar effects only, never a replayable payload queue.';

COMMENT ON COLUMN nexent.runtime_knowledge_chunk_change_t.mutation_id IS 'Deterministic digest of tenant, issuer, KB and idempotency key.';

COMMENT ON COLUMN nexent.runtime_knowledge_chunk_change_t.tenant_id IS 'Tenant owning the chunk mutation.';

COMMENT ON COLUMN nexent.runtime_knowledge_chunk_change_t.knowledge_id IS 'Existing Management KB identifier; no cross-service foreign key.';

COMMENT ON COLUMN nexent.runtime_knowledge_chunk_change_t.user_id IS 'Actual request issuer; never borrowed from the resource creator.';

COMMENT ON COLUMN nexent.runtime_knowledge_chunk_change_t.chunk_id IS 'Original opaque logical chunk identifier.';

COMMENT ON COLUMN nexent.runtime_knowledge_chunk_change_t.chunk_key IS 'Digest of tenant, KB and logical chunk ID for bounded active-chunk lookup.';

COMMENT ON COLUMN nexent.runtime_knowledge_chunk_change_t.operation IS 'Requested single-chunk create, update or delete operation.';

COMMENT ON COLUMN nexent.runtime_knowledge_chunk_change_t.request_sha256 IS 'Canonical intent digest for idempotency; no raw chunk content is stored.';

COMMENT ON COLUMN nexent.runtime_knowledge_chunk_change_t.resource_revision IS 'Authorized knowledge resource revision at request preparation.';

COMMENT ON COLUMN nexent.runtime_knowledge_chunk_change_t.file_id IS 'Optional genuine canonical file ID; NULL for standalone chunks.';

COMMENT ON COLUMN nexent.runtime_knowledge_chunk_change_t.file_version IS 'Pinned genuine file version; NULL for standalone chunks.';

COMMENT ON COLUMN nexent.runtime_knowledge_chunk_change_t.generation IS 'Pinned published vector generation; NULL for standalone chunks.';

COMMENT ON COLUMN nexent.runtime_knowledge_chunk_change_t.chunk_index IS 'Original ordinal within the pinned file generation; NULL for standalone chunks.';

COMMENT ON COLUMN nexent.runtime_knowledge_chunk_change_t.status IS 'reserved, writing, completed, failed or unknown; unknown blocks replay and cleanup.';

COMMENT ON COLUMN nexent.runtime_knowledge_chunk_change_t.writer_ended IS 'Whether local execution ended; this alone does not resolve an unknown provider write.';

COMMENT ON COLUMN nexent.runtime_knowledge_chunk_change_t.count_delta IS 'Confirmed single-chunk cardinality effect; NULL until confirmed completion.';

COMMENT ON COLUMN nexent.runtime_knowledge_chunk_change_t.commit_epoch IS 'KB mutation epoch assigned atomically at confirmed completion.';

COMMENT ON COLUMN nexent.runtime_knowledge_chunk_change_t.error_code IS 'Bounded diagnostic code without provider details or request content.';

COMMENT ON COLUMN nexent.runtime_knowledge_chunk_change_t.revision IS 'Conditional metadata revision maintained by RecordStore.';

COMMENT ON COLUMN nexent.runtime_knowledge_chunk_change_t.create_time IS 'UTC creation audit time.';

COMMENT ON COLUMN nexent.runtime_knowledge_chunk_change_t.update_time IS 'UTC latest metadata update time.';

COMMENT ON COLUMN nexent.runtime_knowledge_chunk_change_t.created_by IS 'Actual actor that first created this metadata record.';

COMMENT ON COLUMN nexent.runtime_knowledge_chunk_change_t.updated_by IS 'Actual actor performing the latest metadata update.';

CREATE TABLE IF NOT EXISTS nexent.runtime_knowledge_chunk_state_t (
	state_id VARCHAR(64) NOT NULL,
	tenant_id VARCHAR(100) NOT NULL,
	knowledge_id BIGINT NOT NULL,
	epoch BIGINT DEFAULT '0' NOT NULL,
	active_count INTEGER DEFAULT '0' NOT NULL,
	revision INTEGER DEFAULT '0' NOT NULL,
	create_time TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	update_time TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	created_by VARCHAR(100) NOT NULL,
	updated_by VARCHAR(100) NOT NULL,
	PRIMARY KEY (state_id),
	CONSTRAINT uq_chunk_state_scope UNIQUE (tenant_id, knowledge_id),
	CONSTRAINT ck_chunk_state_revision CHECK (knowledge_id > 0 AND epoch >= 0 AND revision >= 0 AND active_count >= 0)
);

COMMENT ON TABLE nexent.runtime_knowledge_chunk_state_t IS 'Runtime per-KB CAS admission and successful mutation revision; no file is invented for standalone chunks.';

COMMENT ON COLUMN nexent.runtime_knowledge_chunk_state_t.state_id IS 'Deterministic per-tenant KB mutation marker key.';

COMMENT ON COLUMN nexent.runtime_knowledge_chunk_state_t.tenant_id IS 'Tenant owning the revision and admission marker.';

COMMENT ON COLUMN nexent.runtime_knowledge_chunk_state_t.knowledge_id IS 'Existing KB identifier in the owning tenant.';

COMMENT ON COLUMN nexent.runtime_knowledge_chunk_state_t.epoch IS 'Successful mutation epoch; failures do not advance it.';

COMMENT ON COLUMN nexent.runtime_knowledge_chunk_state_t.active_count IS 'Reserved, writing or unknown mutations; confirmed completion or failure releases one admission.';

COMMENT ON COLUMN nexent.runtime_knowledge_chunk_state_t.revision IS 'Conditional metadata revision maintained by RecordStore.';

COMMENT ON COLUMN nexent.runtime_knowledge_chunk_state_t.create_time IS 'UTC creation audit time.';

COMMENT ON COLUMN nexent.runtime_knowledge_chunk_state_t.update_time IS 'UTC latest metadata update time.';

COMMENT ON COLUMN nexent.runtime_knowledge_chunk_state_t.created_by IS 'Actual actor that first created this metadata record.';

COMMENT ON COLUMN nexent.runtime_knowledge_chunk_state_t.updated_by IS 'Actual actor performing the latest metadata update.';

-- Source migration: v2.9.0_031_runtime_collection_setup.sql
-- Source SHA-256: 7b7fb86328ef686b543b33c591afdbe5f0ead642f476d7393c3dd9714916a5fa

ALTER TABLE nexent.runtime_knowledge_chunk_state_t
    ADD COLUMN IF NOT EXISTS collection_setup JSONB;

COMMENT ON COLUMN nexent.runtime_knowledge_chunk_state_t.collection_setup IS
    'Current bounded collection setup owner, dimensions, model binding and unknown-result fence; NULL permits normal KB lifecycle operations.';

-- Source migration: v2.9.0_032_legacy_knowledge_file_identity.sql
-- Source SHA-256: cb6a597aff80a1c21235611f7907e2b29192ff149d82ffca1745f91e4b848477

CREATE TABLE IF NOT EXISTS nexent.knowledge_legacy_file_identity_t (
    original_file_id VARCHAR(64) PRIMARY KEY,
    standard_file_id VARCHAR(32) NOT NULL UNIQUE,
    tenant_id VARCHAR(100) NOT NULL,
    knowledge_id BIGINT NOT NULL,
    lifecycle_revision BIGINT NOT NULL,
    source_generation INTEGER NOT NULL,
    plan_sha256 VARCHAR(64) NOT NULL,
    version BIGINT NOT NULL,
    created_by VARCHAR(100) NOT NULL,
    updated_by VARCHAR(100) NOT NULL,
    create_time TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    update_time TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CHECK (standard_file_id ~ '^[0-9a-f]{32}$'),
    CHECK (plan_sha256 ~ '^[0-9a-f]{64}$'),
    CHECK (knowledge_id > 0 AND lifecycle_revision >= 0 AND source_generation >= 0 AND version > 0)
);

COMMENT ON TABLE nexent.knowledge_legacy_file_identity_t IS
    'Reserved Runtime identity for a historical Management file. Reservation alone does not re-key or authorize ingestion.';

-- Source migration: v2.9.0_033_activate_legacy_file_identity.sql
-- Source SHA-256: f5b19338a4c4d8129454d5758cbe9cc1d46abfc880941a23243caf63e58e28a8

ALTER TABLE nexent.knowledge_legacy_file_identity_t
    ADD COLUMN IF NOT EXISTS activated_at TIMESTAMPTZ;

COMMENT ON COLUMN nexent.knowledge_legacy_file_identity_t.activated_at IS
    'Set in the same transaction that moves the lifecycle row to the standard ID.';

-- Source migration: v2.9.0_034_runtime_native_chunk_mutations.sql
-- Source SHA-256: ab37e18e056222ab0a6785a9a0e9d33f908c0229a7dea0b12e44e4e4de610f59

ALTER TABLE nexent.runtime_knowledge_chunk_change_t
    ADD COLUMN IF NOT EXISTS native_documents boolean NOT NULL DEFAULT false;

COMMENT ON COLUMN nexent.runtime_knowledge_chunk_change_t.native_documents IS
    'Physical mutation target uses the original knowledge index.';

-- Source migration: v2.9.0_035_file_cleanse_released_status.sql
-- Source SHA-256: b95965edbaf43abefcaafa5b40ce423c9289154c3135aefb64bcf876191bb6d4

-- The cleanup worker records released after confirming private artifact absence.
ALTER TABLE nexent.file_cleanse_job_t
    DROP CONSTRAINT IF EXISTS ck_file_cleanse_job_1,
    ADD CONSTRAINT ck_file_cleanse_job_1
        CHECK (status IN ('queued', 'running', 'completed', 'failed', 'cancelled', 'released'));

-- Source migration: v2.9.1_002_repository_review_metadata.sql
-- Source SHA-256: 2fc9f52b308789507ea7b9d6886aebd4da7d37649f733e76c247c3ae001e3d54

-- Preserve the installation source link independently of resource review storage.

ALTER TABLE nexent.ag_skill_info_t
    ADD COLUMN IF NOT EXISTS source_repository_id BIGINT NULL;
COMMENT ON COLUMN nexent.ag_skill_info_t.source_repository_id IS
    'Source Skill repository listing ID for an installed copy; NULL when not associated';

-- Historical identities, business timestamps and installation sources are not inferred.
-- Query indexes will be added with the actual query implementation and plan evidence.

-- Source migration: v2.9.1_003_repository_review_indexes.sql
-- Source SHA-256: 513491c2d430cdabb1a69c28b85edcd55ae49da635bd1eb29b11a51b772e2ce5

-- Index the installation source relationship; reviews use the independent review table.
CREATE INDEX IF NOT EXISTS ix_ag_skill_info_repository_source
    ON nexent.ag_skill_info_t (tenant_id, source_repository_id)
    WHERE delete_flag <> 'Y';

-- Source migration: v2.9.1_004_review_preflight.sql
-- Source SHA-256: 9580d2903298d8afb928a633db6059496aaf0fa55f9de34a37746954896d3288

-- The deployment preflight runs this block read-only. The import repeats it
-- under the repository locks and writes the exact records it validated.
DO $review_upgrade$
DECLARE
    importing boolean := coalesce(current_setting('nexent.import_legacy_reviews', true), '') = 'on';
    imported boolean := false;
    skill_retirement_applied boolean := false;
    candidate record;
    submitter text;
    archive_size integer;
    problems integer := 0;
BEGIN
    IF to_regclass('nexent.schema_migrations') IS NOT NULL THEN
        SELECT EXISTS (
            SELECT 1 FROM nexent.schema_migrations WHERE status IN ('applied','baselined')
            AND migration_id IN ('v2.8.0_004_resource_review_submissions.sql',
                                 'v2.9.0_018_resource_review_submissions.sql',
                                 'v2.9.1_005_resource_review_submissions.sql',
                                 'v2.10.0_merged_migrations.sql',
                                 '__once_resource_review_import_v1')
        ) INTO imported;
        SELECT EXISTS (
            SELECT 1 FROM nexent.schema_migrations WHERE status IN ('applied','baselined')
            AND migration_id IN ('v2.9.0_020_retire_obsolete_skill_listings.sql',
                                 'v2.10.0_merged_migrations.sql',
                                 '__once_obsolete_skill_listings_retired_v1')
        ) INTO skill_retirement_applied;
    END IF;
    IF imported THEN
        -- Only the old branch migration needs correction. Preserve settled decisions.
        IF EXISTS (SELECT 1 FROM nexent.schema_migrations
                   WHERE migration_id IN ('v2.9.0_018_resource_review_submissions.sql',
                                          'v2.9.1_005_resource_review_submissions.sql',
                                          'v2.10.0_merged_migrations.sql',
                                          '__once_resource_review_import_v1')
                     AND status IN ('applied','baselined')) THEN RETURN; END IF;
        FOR candidate IN
            SELECT r.*,r.resource_snapshot->'payload' AS payload
            FROM nexent.ag_resource_review_t r WHERE r.created_by='review_migration'
              AND r.review_status='pending_review' AND r.delete_flag='N'
        LOOP
            SELECT nullif(btrim(n.created_by),'') INTO submitter FROM nexent.notification_t n
            WHERE n.event_type='repository_review_pending' AND n.tenant_id=candidate.tenant_id
              AND ((n.resource_type=candidate.resource_type || '_repository' AND n.unique_id=candidate.repository_id)
                OR (n.resource_type='resource_review' AND n.unique_id=candidate.review_id))
              AND n.is_active AND n.delete_flag='N' ORDER BY n.notification_id DESC LIMIT 1;
            IF submitter IS NULL AND candidate.resource_type <> 'mcp' THEN
                submitter := nullif(btrim(candidate.payload->>'publisher_user_id'),'');
            ELSIF submitter IS NULL AND candidate.payload->>'updated_by'=candidate.payload->>'user_id' THEN
                submitter := nullif(btrim(candidate.payload->>'user_id'),'');
            END IF;
            IF submitter IS NULL THEN
                problems := problems + 1;
                RAISE WARNING 'Review upgrade: tenant=%, kind=%, listing=%: unresolved submitter',
                    candidate.tenant_id,candidate.resource_type,candidate.repository_id;
                CONTINUE;
            END IF;
            IF importing AND submitter <> candidate.submitted_user_id THEN
                UPDATE nexent.ag_resource_review_t SET submitted_user_id=submitter WHERE review_id=candidate.review_id;
            END IF;
        END LOOP;
        IF problems > 0 THEN RAISE EXCEPTION '% unresolved review submissions', problems; END IF;
        RETURN;
    END IF;
    IF NOT importing AND (to_regclass('nexent.ag_agent_repository_t') IS NULL
       OR to_regclass('nexent.ag_skill_repository_t') IS NULL
       OR to_regclass('nexent.mcp_market_record_t') IS NULL
       OR to_regclass('nexent.notification_t') IS NULL) THEN
        RAISE NOTICE 'Review preflight deferred until prerequisite schema migrations complete';
        RETURN;
    END IF;

    FOR candidate IN
        WITH pending AS (
            SELECT 'agent' AS kind, r.publisher_tenant_id AS tenant, r.agent_repository_id AS listing,
                   r.agent_id AS source, r.version_no AS version, r.publisher_user_id AS publisher,
                   s.agent_id IS NOT NULL AS source_exists, to_jsonb(r) AS payload, r.update_time AS submitted
            FROM nexent.ag_agent_repository_t r LEFT JOIN nexent.ag_tenant_agent_t s
              ON (s.tenant_id,s.agent_id,s.version_no) = (r.publisher_tenant_id,r.agent_id,r.version_no)
             AND s.delete_flag <> 'Y'
            WHERE r.status='pending_review' AND r.delete_flag <> 'Y'
            UNION ALL
            SELECT 'skill',r.publisher_tenant_id,r.skill_repository_id,r.skill_id,NULL,r.publisher_user_id,
                   s.skill_id IS NOT NULL,to_jsonb(r),r.update_time
            FROM nexent.ag_skill_repository_t r LEFT JOIN nexent.ag_skill_info_t s
              ON (s.tenant_id,s.skill_id) = (r.publisher_tenant_id,r.skill_id) AND s.delete_flag <> 'Y'
            WHERE r.status='pending_review' AND r.delete_flag <> 'Y'
              -- Before retirement runs, defer only the rows that it will retire.
              AND (importing OR skill_retirement_applied OR r.delete_flag <> 'N' OR EXISTS (
                  SELECT 1 FROM nexent.ag_skill_info_t active_skill
                  WHERE active_skill.skill_id = r.skill_id AND active_skill.delete_flag = 'N'
              ))
            UNION ALL
            SELECT 'mcp',r.tenant_id,r.market_id,r.source_mcp_id,NULL,r.user_id,
                   s.mcp_id IS NOT NULL,to_jsonb(r),r.update_time
            FROM nexent.mcp_market_record_t r LEFT JOIN nexent.mcp_record_t s
              ON (s.tenant_id,s.mcp_id) = (r.tenant_id,r.source_mcp_id) AND s.delete_flag <> 'Y'
            WHERE r.review_status='pending_review' AND r.delete_flag <> 'Y'
        )
        SELECT p.*, count(*) OVER (PARTITION BY tenant,kind,source) AS pending_count
        FROM pending p
    LOOP
        BEGIN
            IF NOT candidate.source_exists THEN RAISE EXCEPTION 'missing source'; END IF;
            IF candidate.submitted IS NULL THEN RAISE EXCEPTION 'missing submission time'; END IF;
            IF candidate.pending_count > 1 THEN RAISE EXCEPTION 'duplicate pending submissions'; END IF;
            IF candidate.kind='agent' AND NOT coalesce((candidate.payload->'agent_info_json')
                ?& ARRAY['agent_id','agent_info','mcp_info'], false) THEN
                RAISE EXCEPTION 'invalid agent snapshot';
            ELSIF candidate.kind='skill' THEN
                archive_size := length(decode(candidate.payload->>'skill_zip_base64','base64'));
                IF candidate.payload->>'skill_info_json' IS NULL OR coalesce(archive_size,0)<22 THEN
                    RAISE EXCEPTION 'invalid skill snapshot';
                END IF;
            ELSIF candidate.kind='mcp' AND candidate.payload->>'mcp_name' IS NULL THEN
                RAISE EXCEPTION 'missing MCP name';
            END IF;

            SELECT nullif(btrim(n.created_by),'') INTO submitter FROM nexent.notification_t n
            WHERE n.event_type='repository_review_pending' AND n.resource_type=candidate.kind || '_repository'
              AND n.tenant_id=candidate.tenant AND n.unique_id=candidate.listing
              AND n.is_active AND n.delete_flag='N'
            ORDER BY n.notification_id DESC LIMIT 1;
            -- A delegated MCP resubmission retains the original owner. Without
            -- the event, only use that owner if the listing audit agrees.
            IF submitter IS NULL AND (candidate.kind <> 'mcp' OR
                candidate.payload->>'updated_by' IS NOT DISTINCT FROM candidate.publisher) THEN
                submitter := nullif(btrim(candidate.publisher),'');
            END IF;
            IF submitter IS NULL THEN RAISE EXCEPTION 'unresolved submitter'; END IF;

            IF importing THEN
                IF EXISTS (SELECT 1 FROM nexent.ag_resource_review_t WHERE tenant_id=candidate.tenant
                           AND resource_type=candidate.kind AND repository_id=candidate.listing
                           AND created_by='review_migration') THEN CONTINUE; END IF;
                INSERT INTO nexent.ag_resource_review_t
                    (tenant_id,resource_type,source_resource_id,version_no,repository_id,submitted_user_id,
                     submitted_at,submit_description,resource_snapshot,created_by,updated_by)
                VALUES (candidate.tenant,candidate.kind,candidate.source,candidate.version,candidate.listing,
                        submitter,candidate.submitted AT TIME ZONE 'UTC',candidate.payload->>'content',
                        jsonb_build_object('schema_version',1,'payload',candidate.payload),
                        'review_migration','review_migration');
            END IF;
        EXCEPTION WHEN OTHERS THEN
            problems := problems + 1;
            RAISE WARNING 'Review upgrade: tenant=%, kind=%, listing=%: %',
                candidate.tenant,candidate.kind,candidate.listing,SQLERRM;
        END;
    END LOOP;
    IF problems > 0 THEN RAISE EXCEPTION '% invalid review submissions', problems; END IF;
END
$review_upgrade$;

-- Source migration: v2.9.1_005_resource_review_submissions.sql
-- Source SHA-256: d76048695950c174b1cb77fa7fcf340bca2bd69cbc290629c7a5489c33d3ef00

-- Run with submission and decision writers stopped; migrate legacy pending submissions atomically.
BEGIN;
LOCK TABLE nexent.ag_agent_repository_t, nexent.ag_skill_repository_t, nexent.mcp_market_record_t IN ACCESS EXCLUSIVE MODE;
CREATE TABLE IF NOT EXISTS nexent.ag_resource_review_t (
 review_id BIGSERIAL PRIMARY KEY,
 tenant_id VARCHAR(100) NOT NULL,
 resource_type VARCHAR(30) NOT NULL CHECK (resource_type IN ('agent','skill','mcp')),
 source_resource_id BIGINT NOT NULL,
 version_no INTEGER,
 repository_id BIGINT,
 submitted_user_id VARCHAR(100) NOT NULL,
 submitted_at TIMESTAMPTZ NOT NULL,
 submit_description TEXT,
 resource_snapshot JSONB NOT NULL,
 review_status VARCHAR(30) NOT NULL DEFAULT 'pending_review' CHECK (review_status IN ('pending_review','approved','rejected')),
 review_comment TEXT,
 reviewed_by VARCHAR(100),
 reviewed_at TIMESTAMPTZ,
 created_by VARCHAR(100), create_time TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
 updated_by VARCHAR(100), update_time TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
 delete_flag VARCHAR(1) NOT NULL DEFAULT 'N',
 CHECK ((resource_type = 'agent' AND version_no IS NOT NULL AND version_no >= 0)
     OR (resource_type <> 'agent' AND version_no IS NULL))
);
COMMENT ON TABLE nexent.ag_resource_review_t IS 'Immutable submitted resource snapshots and final decisions; publishing occurs only on approval';
COMMENT ON COLUMN nexent.ag_resource_review_t.review_id IS 'Independent submission identifier';
COMMENT ON COLUMN nexent.ag_resource_review_t.tenant_id IS 'Resource owner tenant';
COMMENT ON COLUMN nexent.ag_resource_review_t.resource_type IS 'Resource kind: agent, skill or mcp';
COMMENT ON COLUMN nexent.ag_resource_review_t.source_resource_id IS 'Original local resource identifier';
COMMENT ON COLUMN nexent.ag_resource_review_t.version_no IS 'Agent version; NULL for Skill and MCP';
COMMENT ON COLUMN nexent.ag_resource_review_t.repository_id IS 'Published listing ID; nullable before initial approval';
COMMENT ON COLUMN nexent.ag_resource_review_t.submitted_user_id IS 'Internal submitter ID; legacy pending rows use submission evidence';
COMMENT ON COLUMN nexent.ag_resource_review_t.submitted_at IS 'Submission instant; legacy pending rows use original update time interpreted as UTC';
COMMENT ON COLUMN nexent.ag_resource_review_t.submit_description IS 'Submission listing description, migrated from legacy content';
COMMENT ON COLUMN nexent.ag_resource_review_t.resource_snapshot IS 'Schema-versioned immutable publication payload';
COMMENT ON COLUMN nexent.ag_resource_review_t.review_status IS 'Independent submission state: pending_review, approved or rejected';
COMMENT ON COLUMN nexent.ag_resource_review_t.review_comment IS 'Final review opinion';
COMMENT ON COLUMN nexent.ag_resource_review_t.reviewed_by IS 'Decision actor internal ID';
COMMENT ON COLUMN nexent.ag_resource_review_t.reviewed_at IS 'Decision instant; publication instant for approvals';
COMMENT ON COLUMN nexent.ag_resource_review_t.created_by IS 'Creating actor';
COMMENT ON COLUMN nexent.ag_resource_review_t.create_time IS 'Creation time';
COMMENT ON COLUMN nexent.ag_resource_review_t.updated_by IS 'Last updating actor';
COMMENT ON COLUMN nexent.ag_resource_review_t.update_time IS 'Last update time';
COMMENT ON COLUMN nexent.ag_resource_review_t.delete_flag IS 'Soft deletion marker N or Y';

SET LOCAL nexent.import_legacy_reviews = 'on';
-- Begin expanded include: v2.9.1_004_review_preflight.sql

-- The deployment preflight runs this block read-only. The import repeats it
-- under the repository locks and writes the exact records it validated.
DO $review_upgrade$
DECLARE
    importing boolean := coalesce(current_setting('nexent.import_legacy_reviews', true), '') = 'on';
    imported boolean := false;
    skill_retirement_applied boolean := false;
    candidate record;
    submitter text;
    archive_size integer;
    problems integer := 0;
BEGIN
    IF to_regclass('nexent.schema_migrations') IS NOT NULL THEN
        SELECT EXISTS (
            SELECT 1 FROM nexent.schema_migrations WHERE status IN ('applied','baselined')
            AND migration_id IN ('v2.8.0_004_resource_review_submissions.sql',
                                 'v2.9.0_018_resource_review_submissions.sql',
                                 'v2.9.1_005_resource_review_submissions.sql',
                                 'v2.10.0_merged_migrations.sql',
                                 '__once_resource_review_import_v1')
        ) INTO imported;
        SELECT EXISTS (
            SELECT 1 FROM nexent.schema_migrations WHERE status IN ('applied','baselined')
            AND migration_id IN ('v2.9.0_020_retire_obsolete_skill_listings.sql',
                                 'v2.10.0_merged_migrations.sql',
                                 '__once_obsolete_skill_listings_retired_v1')
        ) INTO skill_retirement_applied;
    END IF;
    IF imported THEN
        -- Only the old branch migration needs correction. Preserve settled decisions.
        IF EXISTS (SELECT 1 FROM nexent.schema_migrations
                   WHERE migration_id IN ('v2.9.0_018_resource_review_submissions.sql',
                                          'v2.9.1_005_resource_review_submissions.sql',
                                          'v2.10.0_merged_migrations.sql',
                                          '__once_resource_review_import_v1')
                     AND status IN ('applied','baselined')) THEN RETURN; END IF;
        FOR candidate IN
            SELECT r.*,r.resource_snapshot->'payload' AS payload
            FROM nexent.ag_resource_review_t r WHERE r.created_by='review_migration'
              AND r.review_status='pending_review' AND r.delete_flag='N'
        LOOP
            SELECT nullif(btrim(n.created_by),'') INTO submitter FROM nexent.notification_t n
            WHERE n.event_type='repository_review_pending' AND n.tenant_id=candidate.tenant_id
              AND ((n.resource_type=candidate.resource_type || '_repository' AND n.unique_id=candidate.repository_id)
                OR (n.resource_type='resource_review' AND n.unique_id=candidate.review_id))
              AND n.is_active AND n.delete_flag='N' ORDER BY n.notification_id DESC LIMIT 1;
            IF submitter IS NULL AND candidate.resource_type <> 'mcp' THEN
                submitter := nullif(btrim(candidate.payload->>'publisher_user_id'),'');
            ELSIF submitter IS NULL AND candidate.payload->>'updated_by'=candidate.payload->>'user_id' THEN
                submitter := nullif(btrim(candidate.payload->>'user_id'),'');
            END IF;
            IF submitter IS NULL THEN
                problems := problems + 1;
                RAISE WARNING 'Review upgrade: tenant=%, kind=%, listing=%: unresolved submitter',
                    candidate.tenant_id,candidate.resource_type,candidate.repository_id;
                CONTINUE;
            END IF;
            IF importing AND submitter <> candidate.submitted_user_id THEN
                UPDATE nexent.ag_resource_review_t SET submitted_user_id=submitter WHERE review_id=candidate.review_id;
            END IF;
        END LOOP;
        IF problems > 0 THEN RAISE EXCEPTION '% unresolved review submissions', problems; END IF;
        RETURN;
    END IF;
    IF NOT importing AND (to_regclass('nexent.ag_agent_repository_t') IS NULL
       OR to_regclass('nexent.ag_skill_repository_t') IS NULL
       OR to_regclass('nexent.mcp_market_record_t') IS NULL
       OR to_regclass('nexent.notification_t') IS NULL) THEN
        RAISE NOTICE 'Review preflight deferred until prerequisite schema migrations complete';
        RETURN;
    END IF;

    FOR candidate IN
        WITH pending AS (
            SELECT 'agent' AS kind, r.publisher_tenant_id AS tenant, r.agent_repository_id AS listing,
                   r.agent_id AS source, r.version_no AS version, r.publisher_user_id AS publisher,
                   s.agent_id IS NOT NULL AS source_exists, to_jsonb(r) AS payload, r.update_time AS submitted
            FROM nexent.ag_agent_repository_t r LEFT JOIN nexent.ag_tenant_agent_t s
              ON (s.tenant_id,s.agent_id,s.version_no) = (r.publisher_tenant_id,r.agent_id,r.version_no)
             AND s.delete_flag <> 'Y'
            WHERE r.status='pending_review' AND r.delete_flag <> 'Y'
            UNION ALL
            SELECT 'skill',r.publisher_tenant_id,r.skill_repository_id,r.skill_id,NULL,r.publisher_user_id,
                   s.skill_id IS NOT NULL,to_jsonb(r),r.update_time
            FROM nexent.ag_skill_repository_t r LEFT JOIN nexent.ag_skill_info_t s
              ON (s.tenant_id,s.skill_id) = (r.publisher_tenant_id,r.skill_id) AND s.delete_flag <> 'Y'
            WHERE r.status='pending_review' AND r.delete_flag <> 'Y'
              -- Before retirement runs, defer only the rows that it will retire.
              AND (importing OR skill_retirement_applied OR r.delete_flag <> 'N' OR EXISTS (
                  SELECT 1 FROM nexent.ag_skill_info_t active_skill
                  WHERE active_skill.skill_id = r.skill_id AND active_skill.delete_flag = 'N'
              ))
            UNION ALL
            SELECT 'mcp',r.tenant_id,r.market_id,r.source_mcp_id,NULL,r.user_id,
                   s.mcp_id IS NOT NULL,to_jsonb(r),r.update_time
            FROM nexent.mcp_market_record_t r LEFT JOIN nexent.mcp_record_t s
              ON (s.tenant_id,s.mcp_id) = (r.tenant_id,r.source_mcp_id) AND s.delete_flag <> 'Y'
            WHERE r.review_status='pending_review' AND r.delete_flag <> 'Y'
        )
        SELECT p.*, count(*) OVER (PARTITION BY tenant,kind,source) AS pending_count
        FROM pending p
    LOOP
        BEGIN
            IF NOT candidate.source_exists THEN RAISE EXCEPTION 'missing source'; END IF;
            IF candidate.submitted IS NULL THEN RAISE EXCEPTION 'missing submission time'; END IF;
            IF candidate.pending_count > 1 THEN RAISE EXCEPTION 'duplicate pending submissions'; END IF;
            IF candidate.kind='agent' AND NOT coalesce((candidate.payload->'agent_info_json')
                ?& ARRAY['agent_id','agent_info','mcp_info'], false) THEN
                RAISE EXCEPTION 'invalid agent snapshot';
            ELSIF candidate.kind='skill' THEN
                archive_size := length(decode(candidate.payload->>'skill_zip_base64','base64'));
                IF candidate.payload->>'skill_info_json' IS NULL OR coalesce(archive_size,0)<22 THEN
                    RAISE EXCEPTION 'invalid skill snapshot';
                END IF;
            ELSIF candidate.kind='mcp' AND candidate.payload->>'mcp_name' IS NULL THEN
                RAISE EXCEPTION 'missing MCP name';
            END IF;

            SELECT nullif(btrim(n.created_by),'') INTO submitter FROM nexent.notification_t n
            WHERE n.event_type='repository_review_pending' AND n.resource_type=candidate.kind || '_repository'
              AND n.tenant_id=candidate.tenant AND n.unique_id=candidate.listing
              AND n.is_active AND n.delete_flag='N'
            ORDER BY n.notification_id DESC LIMIT 1;
            -- A delegated MCP resubmission retains the original owner. Without
            -- the event, only use that owner if the listing audit agrees.
            IF submitter IS NULL AND (candidate.kind <> 'mcp' OR
                candidate.payload->>'updated_by' IS NOT DISTINCT FROM candidate.publisher) THEN
                submitter := nullif(btrim(candidate.publisher),'');
            END IF;
            IF submitter IS NULL THEN RAISE EXCEPTION 'unresolved submitter'; END IF;

            IF importing THEN
                IF EXISTS (SELECT 1 FROM nexent.ag_resource_review_t WHERE tenant_id=candidate.tenant
                           AND resource_type=candidate.kind AND repository_id=candidate.listing
                           AND created_by='review_migration') THEN CONTINUE; END IF;
                INSERT INTO nexent.ag_resource_review_t
                    (tenant_id,resource_type,source_resource_id,version_no,repository_id,submitted_user_id,
                     submitted_at,submit_description,resource_snapshot,created_by,updated_by)
                VALUES (candidate.tenant,candidate.kind,candidate.source,candidate.version,candidate.listing,
                        submitter,candidate.submitted AT TIME ZONE 'UTC',candidate.payload->>'content',
                        jsonb_build_object('schema_version',1,'payload',candidate.payload),
                        'review_migration','review_migration');
            END IF;
        EXCEPTION WHEN OTHERS THEN
            problems := problems + 1;
            RAISE WARNING 'Review upgrade: tenant=%, kind=%, listing=%: %',
                candidate.tenant,candidate.kind,candidate.listing,SQLERRM;
        END;
    END LOOP;
    IF problems > 0 THEN RAISE EXCEPTION '% invalid review submissions', problems; END IF;
END
$review_upgrade$;
-- End expanded include: v2.9.1_004_review_preflight.sql

-- Preserve notification IDs and receivers, including their read flags.
UPDATE nexent.notification_t n
SET resource_type='resource_review', unique_id=r.review_id,
    details=coalesce(n.details,'{}'::jsonb) ||
        jsonb_build_object('resource_type',r.resource_type,'review_id',r.review_id::text),
    is_active=(r.review_status='pending_review')
FROM nexent.ag_resource_review_t r
WHERE r.created_by='review_migration' AND r.delete_flag='N'
  AND n.event_type='repository_review_pending' AND n.is_active AND n.delete_flag='N'
  AND n.tenant_id=r.tenant_id AND n.resource_type=r.resource_type || '_repository'
  AND n.unique_id=r.repository_id;
CREATE INDEX IF NOT EXISTS idx_resource_review_mine ON nexent.ag_resource_review_t
 (tenant_id,submitted_user_id,review_status,submitted_at DESC,review_id DESC) WHERE delete_flag='N';
CREATE INDEX IF NOT EXISTS idx_resource_review_tenant ON nexent.ag_resource_review_t
 (tenant_id,review_status,submitted_at DESC,review_id DESC) WHERE delete_flag='N';
CREATE INDEX IF NOT EXISTS idx_resource_review_source ON nexent.ag_resource_review_t
 (resource_type,tenant_id,source_resource_id,review_status) WHERE delete_flag='N';
CREATE INDEX IF NOT EXISTS idx_resource_review_publication ON nexent.ag_resource_review_t
 (resource_type,tenant_id,repository_id,review_status,reviewed_at DESC) WHERE delete_flag='N';

-- Consolidation compatibility: commit the completion marker with the imported reviews.
INSERT INTO nexent.schema_migrations (migration_id, checksum, status, source_file)
VALUES ('__once_resource_review_import_v1', 'one-shot-v1', 'applied',
        'v2.10.0_merged_migrations.sql')
ON CONFLICT (migration_id) DO NOTHING;

COMMIT;

-- Source migration: v2.9.1_022_group_hierarchy_and_members.sql
-- Source SHA-256: dd523bcfb6c8a0768f59c5f5a6aa1f4ef3e0cf239e9d30ed8a9b74bcd7fa819e

-- Multi-level user groups: parent and ancestor-path columns, path backfill and
-- repair, partial indexes for the hierarchy and membership lookups, and the
-- MAX_GROUP_MEMBERS seed. Every statement is safe to run again.

-- 1. Hierarchy columns; existence and sibling uniqueness are checked by the service.
ALTER TABLE nexent.tenant_group_info_t
    ADD COLUMN IF NOT EXISTS parent_group_id INTEGER;

ALTER TABLE nexent.tenant_group_info_t
    ADD COLUMN IF NOT EXISTS group_path VARCHAR(128);

COMMENT ON COLUMN nexent.tenant_group_info_t.parent_group_id
    IS 'Parent group ID, NULL for top-level groups; logical reference checked by the group service';

COMMENT ON COLUMN nexent.tenant_group_info_t.group_path
    IS 'Ancestor group ID path from the tenant root to this group, e.g. /1/5/12/; used to find a whole subtree';

-- 2. Pre-hierarchy groups were all top-level: backfill only rows without a path.
UPDATE nexent.tenant_group_info_t
SET group_path = '/' || group_id::text || '/',
    parent_group_id = NULL
WHERE group_path IS NULL;

-- 3. Top-level rows still without a path (including soft-deleted ones) get their own ID path.
UPDATE nexent.tenant_group_info_t
SET group_path = '/' || group_id::text || '/'
WHERE group_path IS NULL
  AND parent_group_id IS NULL;

-- 4. Rebuild active paths from the parent chain: children skipped a path-less
-- default group's ID; deleted rows are walked as parents but never rewritten.
WITH RECURSIVE chain AS (
    SELECT group_id,
           group_id AS target_id,
           '/' || group_id::text || '/' AS canonical_path
    FROM nexent.tenant_group_info_t
    WHERE parent_group_id IS NULL

    UNION ALL

    SELECT child.group_id,
           child.group_id,
           chain.canonical_path || child.group_id::text || '/'
    FROM nexent.tenant_group_info_t AS child
    JOIN chain ON child.parent_group_id = chain.group_id
)
UPDATE nexent.tenant_group_info_t AS target
SET group_path = chain.canonical_path
FROM chain
WHERE target.group_id = chain.target_id
  AND target.delete_flag = 'N'
  AND target.group_path IS DISTINCT FROM chain.canonical_path;

-- 5. Partial indexes: every group read filters delete_flag = 'N'.
CREATE INDEX IF NOT EXISTS idx_tenant_group_info_tenant_active
    ON nexent.tenant_group_info_t (tenant_id)
    WHERE delete_flag = 'N';

CREATE INDEX IF NOT EXISTS idx_tenant_group_info_parent_active
    ON nexent.tenant_group_info_t (parent_group_id)
    WHERE delete_flag = 'N';

-- varchar_pattern_ops so subtree lookups by LIKE 'prefix%' can use the index.
CREATE INDEX IF NOT EXISTS idx_tenant_group_info_path_active
    ON nexent.tenant_group_info_t (group_path varchar_pattern_ops)
    WHERE delete_flag = 'N';

CREATE INDEX IF NOT EXISTS idx_tenant_group_user_group_active
    ON nexent.tenant_group_user_t (group_id)
    WHERE delete_flag = 'N';

CREATE INDEX IF NOT EXISTS idx_tenant_group_user_user_active
    ON nexent.tenant_group_user_t (user_id)
    WHERE delete_flag = 'N';

-- 6. Seed the member limit under the shared configuration writer lock; an
-- existing active row (a value saved on the page) is kept.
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
    ('MAX_GROUP_MEMBERS', '1000'::jsonb)
) AS seed(configuration_key, configuration_value)
WHERE NOT EXISTS (
    SELECT 1
    FROM nexent.sys_configuration_t AS existing
    WHERE existing.configuration_key = seed.configuration_key
      AND existing.delete_flag = 'N'
);

COMMIT;

-- Source migration: v2.9.1_023_permission_evolution.sql
-- Source SHA-256: 15ec905816cbb95a50f971350b9caddc6cf79d4693cd9fda1d0d57527b61946f

-- Preserve the legacy permission catalog and backfill resource grants.
ALTER TABLE nexent.role_permission_t
    ADD COLUMN IF NOT EXISTS tenant_id VARCHAR(100) NOT NULL DEFAULT '';
COMMENT ON COLUMN nexent.role_permission_t.tenant_id IS 'Owning tenant identifier; empty for built-in role grants';

CREATE TABLE IF NOT EXISTS nexent.resource_grant_t (
    grant_id SERIAL PRIMARY KEY,
    tenant_id VARCHAR(100) NOT NULL,
    resource_type VARCHAR(30) NOT NULL,
    resource_id VARCHAR(128) NOT NULL,
    scope VARCHAR(20) NOT NULL,
    group_id INTEGER,
    action VARCHAR(30) NOT NULL,
    created_by VARCHAR(100) NOT NULL DEFAULT '',
    create_time TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_by VARCHAR(100) NOT NULL DEFAULT '',
    update_time TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    delete_flag VARCHAR(1) NOT NULL DEFAULT 'N',
    CONSTRAINT resource_grant_scope_group_ck CHECK (
        (scope = 'groups' AND group_id IS NOT NULL) OR (scope = 'all' AND group_id IS NULL)
    )
);

COMMENT ON TABLE nexent.resource_grant_t IS 'Explicit resource access grants for tenant groups or all users';
COMMENT ON COLUMN nexent.resource_grant_t.grant_id IS 'Technical identifier of a resource grant';
COMMENT ON COLUMN nexent.resource_grant_t.tenant_id IS 'Tenant that owns the resource; empty for global models';
COMMENT ON COLUMN nexent.resource_grant_t.resource_type IS 'Resource kind: kb, aidp_kb, agent, mcp, skill, or model';
COMMENT ON COLUMN nexent.resource_grant_t.resource_id IS 'Identifier of the resource within its kind';
COMMENT ON COLUMN nexent.resource_grant_t.scope IS 'Grant audience: groups or all';
COMMENT ON COLUMN nexent.resource_grant_t.group_id IS 'Tenant group identifier; null when the grant applies to all users';
COMMENT ON COLUMN nexent.resource_grant_t.action IS 'Allowed resource action: view, edit, or use';
COMMENT ON COLUMN nexent.resource_grant_t.created_by IS 'Identifier of the actor that supplied the original grant';
COMMENT ON COLUMN nexent.resource_grant_t.create_time IS 'Time this grant record was created';
COMMENT ON COLUMN nexent.resource_grant_t.updated_by IS 'Identifier of the last actor that updated the grant';
COMMENT ON COLUMN nexent.resource_grant_t.update_time IS 'Time of the most recent grant update';
COMMENT ON COLUMN nexent.resource_grant_t.delete_flag IS 'Audit marker; active grants use N and obsolete grants are removed';

CREATE INDEX IF NOT EXISTS ix_resource_grant_resource_active
    ON nexent.resource_grant_t (resource_type, resource_id, tenant_id) WHERE delete_flag = 'N';
CREATE INDEX IF NOT EXISTS ix_resource_grant_group_active
    ON nexent.resource_grant_t (group_id) WHERE group_id IS NOT NULL AND delete_flag = 'N';

-- Read legacy fields through row JSON so a future replay also works after
-- their removal. Ignore stale and cross-tenant group IDs to avoid granting access.
WITH legacy_resources AS (
    SELECT 'kb' AS resource_type, index_name AS resource_id, tenant_id,
           created_by, to_jsonb(kb) AS legacy
    FROM nexent.knowledge_record_t AS kb WHERE delete_flag = 'N'
    UNION ALL
    SELECT 'aidp_kb', kb_id, tenant_id, COALESCE(created_by, owner_user_id), to_jsonb(kb)
    FROM nexent.aidp_kb_permission_t AS kb WHERE delete_flag = 'N'
    UNION ALL
    SELECT 'agent', agent_id::text, tenant_id, created_by, to_jsonb(agent)
    FROM nexent.ag_tenant_agent_t AS agent WHERE delete_flag = 'N'
    UNION ALL
    SELECT 'mcp', mcp_id::text, tenant_id, created_by, to_jsonb(mcp)
    FROM nexent.mcp_record_t AS mcp WHERE delete_flag = 'N'
    UNION ALL
    SELECT 'skill', skill_id::text, tenant_id, created_by, to_jsonb(skill)
    FROM nexent.ag_skill_info_t AS skill WHERE delete_flag = 'N'
), normalized AS (
    SELECT resource_type, resource_id, tenant_id, COALESCE(created_by, '') AS actor_id,
           UPPER(COALESCE(NULLIF(btrim(legacy->>'ingroup_permission'), ''), 'READ_ONLY')) AS permission,
           regexp_replace(COALESCE(legacy->>'group_ids', ''), '[[:space:]\[\]"]', '', 'g') AS groups
    FROM legacy_resources
    WHERE resource_id IS NOT NULL AND tenant_id IS NOT NULL AND legacy ? 'group_ids'
), group_grants AS (
    SELECT n.resource_type, n.resource_id, n.tenant_id, g.group_id,
           CASE WHEN bool_or(n.permission = 'EDIT') THEN 'edit' ELSE 'view' END AS action,
           MIN(n.actor_id) AS actor_id
    FROM normalized AS n
    CROSS JOIN LATERAL regexp_split_to_table(n.groups, ',') AS group_token(value)
    JOIN nexent.tenant_group_info_t AS g
        ON g.group_id = CASE WHEN group_token.value ~ '^[0-9]{1,10}$' THEN group_token.value::BIGINT END
        AND g.tenant_id = n.tenant_id AND g.delete_flag = 'N'
    WHERE n.permission IN ('READ_ONLY', 'EDIT')
    GROUP BY n.resource_type, n.resource_id, n.tenant_id, g.group_id
), proposed AS (
    SELECT tenant_id, resource_type, resource_id, 'groups' AS scope, group_id, action, actor_id
    FROM group_grants
    UNION ALL
    SELECT tenant_id, resource_type, resource_id, 'all', NULL, 'edit', actor_id
    FROM normalized WHERE resource_type = 'mcp' AND groups = ''
    UNION ALL
    SELECT '', 'model', model_id::text, 'all', NULL, 'use', ''
    FROM nexent.model_record_t WHERE delete_flag = 'N'
)
INSERT INTO nexent.resource_grant_t (
    tenant_id, resource_type, resource_id, scope, group_id, action, created_by, updated_by
)
SELECT DISTINCT p.tenant_id, p.resource_type, p.resource_id, p.scope, p.group_id, p.action, p.actor_id, p.actor_id
FROM proposed AS p
WHERE NOT EXISTS (
    SELECT 1 FROM nexent.resource_grant_t AS existing
    WHERE existing.tenant_id = p.tenant_id
        AND existing.resource_type = p.resource_type
        AND existing.resource_id = p.resource_id
        AND existing.delete_flag = 'N'
        AND (p.scope = 'all' OR (existing.scope = p.scope AND existing.group_id = p.group_id))
);

ALTER TABLE nexent.user_account_t
    ADD COLUMN IF NOT EXISTS must_change_password BOOLEAN NOT NULL DEFAULT FALSE;
COMMENT ON COLUMN nexent.user_account_t.must_change_password IS 'Restrict the account until its temporary password is changed';

-- Source migration: v2.9.1_024_account_usernames.sql
-- Source SHA-256: 9be39a1a4beb4e0b76921f81eba7ba1864e97e84c1eaa8a5388a4a0dc80139d4

SELECT pg_advisory_xact_lock(hashtext('account-writers'));

ALTER TABLE nexent.user_account_t ADD COLUMN IF NOT EXISTS username VARCHAR(100);

COMMENT ON COLUMN nexent.user_account_t.username IS
    'Optional account-owned login name, unique across active accounts ignoring case; serialized by account writers';

-- Preserve unambiguous imported names. Legacy collisions keep using email
-- until their owners choose a unique name.
WITH candidates AS (
    SELECT account_id,
           regexp_replace(source_metadata->>'display_name', '^[[:space:]]+|[[:space:]]+$', '', 'g') AS name
    FROM nexent.user_account_t
    WHERE delete_flag = 'N' AND username IS NULL
),
unique_names AS (
    SELECT lower(name) AS name_key
    FROM candidates
    WHERE char_length(name) BETWEEN 1 AND 100 AND name !~ '[@[:cntrl:]]'
    GROUP BY lower(name)
    HAVING count(*) = 1
)
UPDATE nexent.user_account_t AS account
SET username = candidate.name,
    updated_by = 'system',
    update_time = CURRENT_TIMESTAMP
FROM candidates AS candidate
JOIN unique_names ON unique_names.name_key = lower(candidate.name)
WHERE account.account_id = candidate.account_id
  AND NOT EXISTS (
      SELECT 1 FROM nexent.user_account_t AS named
      WHERE named.delete_flag = 'N' AND lower(named.username) = unique_names.name_key
  );

CREATE INDEX IF NOT EXISTS ix_user_account_username
ON nexent.user_account_t (lower(username))
WHERE delete_flag = 'N' AND username IS NOT NULL;

-- Source migration: v2.9.2_001_conversation_history_paging.sql
-- Source SHA-256: e8b0bed4707b4067591fd6f3368ad06350f6a7fbf7fbc75bd52914026ab904dd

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

-- Source migration: v2.9.2_001_ops_compaction_outbox.sql
-- Source SHA-256: 22bff865f2100a3bc6c0eec73bafd93a129a3cef4e30349afc0f71c5c8ff6f90

CREATE TABLE IF NOT EXISTS nexent.ops_compaction_outbox_t (
    id SERIAL PRIMARY KEY,
    tenant_id VARCHAR(100) NOT NULL,
    run_id VARCHAR(128) NOT NULL,
    payload JSONB NOT NULL,
    queued_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT uq_ops_compaction_outbox_tenant_run UNIQUE (tenant_id, run_id)
);

-- Upgrade databases initialized by an earlier pre-merge build.
DO $migration$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conrelid = 'nexent.ops_compaction_outbox_t'::regclass
          AND conname = 'uq_ops_compaction_outbox_tenant_run'
    ) THEN
        ALTER TABLE nexent.ops_compaction_outbox_t
            ADD COLUMN id SERIAL,
            DROP CONSTRAINT ops_compaction_outbox_t_pkey,
            ADD PRIMARY KEY (id),
            ADD CONSTRAINT uq_ops_compaction_outbox_tenant_run UNIQUE (tenant_id, run_id);
    END IF;
END;
$migration$;

COMMENT ON COLUMN nexent.ops_compaction_outbox_t.id IS 'Generated identifier for the queued record';

COMMENT ON TABLE nexent.ops_compaction_outbox_t IS 'Confirmed chat compaction facts awaiting durable transfer to Ops';
COMMENT ON COLUMN nexent.ops_compaction_outbox_t.payload IS 'Structured monitoring fact without message content or user identity';
CREATE INDEX IF NOT EXISTS idx_ops_compaction_outbox_ready
    ON nexent.ops_compaction_outbox_t (queued_at, tenant_id, run_id);

-- Source migration: v2.9.2_001_skill_tool_binding.sql
-- Source SHA-256: 3f8bbcfec82d8bf80eb3bba38b4ec7502ed1f89286c651f716675b3ea0e70f4b

ALTER TABLE nexent.ag_skill_instance_t
    ADD COLUMN IF NOT EXISTS uses_shared_tool_config boolean NOT NULL DEFAULT false,
    ADD COLUMN IF NOT EXISTS selected_tool_ids integer[];

COMMENT ON COLUMN nexent.ag_skill_instance_t.uses_shared_tool_config IS
    'The Agent version uses a paired explicit Tool instance for this Skill configuration';
COMMENT ON COLUMN nexent.ag_skill_instance_t.selected_tool_ids IS
    'Tool IDs explicitly selected for this versioned Skill binding; NULL preserves legacy selection.';

ALTER TABLE nexent.ag_tool_instance_t
    ADD COLUMN IF NOT EXISTS is_skill_dependency_only boolean NOT NULL DEFAULT false;
COMMENT ON COLUMN nexent.ag_tool_instance_t.is_skill_dependency_only IS
    'Tool selection was inherited solely from a shared official Skill';

-- Source migration: v2.9.2_002_conversation_question_directory.sql
-- Source SHA-256: 38129e127e42ed98396453f37d22e5f5131a3f17e397ca16b9053a6c878791ed

-- Locate one user question per logical turn in descending cursor order.
CREATE INDEX IF NOT EXISTS idx_conversation_message_question_turn
    ON nexent.conversation_message_t
    (conversation_id, (COALESCE((message_index >> 1)::bigint, 2147483648::bigint + message_id)) DESC, message_id)
    WHERE delete_flag = 'N' AND message_role = 'user';

-- Source migration: v2.9.2_003_email_usernames.sql
-- Source SHA-256: c04db646cd21f21c01b6143c4ed2cfe81ad2ba3351f01da38be992ac3bd82181

DO $backfill$
BEGIN
    PERFORM pg_advisory_xact_lock(hashtext('account-writers'));

    -- Imported display names take precedence. Leave all ambiguous prefixes unassigned.
    WITH candidates AS (
        SELECT account_id, split_part(btrim(user_email), '@', 1) AS name
        FROM nexent.user_account_t
        WHERE delete_flag = 'N'
          AND (username IS NULL OR username ~ '^[[:space:]]*$')
          AND btrim(user_email) ~ '^[^@[:space:][:cntrl:]]{1,100}@[^@[:space:][:cntrl:]]+$'
    ),
    unique_names AS (
        SELECT lower(name) AS name_key
        FROM candidates
        GROUP BY lower(name)
        HAVING count(*) = 1
    )
    UPDATE nexent.user_account_t AS account
    SET username = candidate.name,
        updated_by = 'system',
        update_time = CURRENT_TIMESTAMP
    FROM candidates AS candidate
    JOIN unique_names ON unique_names.name_key = lower(candidate.name)
    WHERE account.account_id = candidate.account_id
      AND NOT EXISTS (
          SELECT 1 FROM nexent.user_account_t AS named
          WHERE named.delete_flag = 'N' AND lower(named.username) = unique_names.name_key
      );
END;
$backfill$;

-- Source migration: v2.9.2_003_first_turn_pending.sql
-- Source SHA-256: 145cf68cf2db213de496ead366906149cb9826be8e86e4d29e3fc359c854efea

-- Queued first turns have no prepared message index and are absent from the projection index.
CREATE INDEX IF NOT EXISTS idx_conversation_admission_first_turn_pending
    ON nexent.conversation_run_admission_t (conversation_id)
    WHERE status IN ('first_queued', 'first_preparing', 'dispatching') AND delete_flag = 'N';

-- Source migration: v2.9.2_003_sandbox_network_allowlist.sql
-- Source SHA-256: 07420201875294389a8ff0d6d6c0a83a47c8a5e687d00050e45d8ec2709869e3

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

-- Source migration: v2.9.2_003_system_configuration_hot_batch2.sql
-- Source SHA-256: cc935b7ab83cb69da448c82fd572da17dfcde2d57a336478a4a6ff8dcbf5ba02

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
    ('DREAMING_SCHEDULER_MAX_CONCURRENCY', '2'::jsonb),
    ('AGENT_AUTOMATION_DEFAULT_TIMEOUT_SECONDS', '1800'::jsonb),
    ('AGENT_AUTOMATION_MIN_INTERVAL_SECONDS', '5'::jsonb),
    ('NORTHBOUND_IDEMPOTENCY_TTL_SECONDS', '600'::jsonb),
    ('MMR_LAMBDA', '0.7'::jsonb),
    ('MMR_CANDIDATE_TOP_K', '10'::jsonb),
    ('MMR_FINAL_TOP_K', '5'::jsonb),
    ('MMR_DUPLICATE_THRESHOLD', '0.92'::jsonb),
    ('MEMORY_TOKEN_BUDGET', '2000'::jsonb),
    ('RECENCY_HALF_LIFE_DAYS', '14'::jsonb),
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

-- Source migration: v2.9.2_004_aidp_retrieval_params.sql
-- Source SHA-256: 54667d599db048999dd72c7cd16344441197943e0b897ccd8c01d550fb5d13ba

-- Add missing SDK descriptors without changing saved draft or published values.
UPDATE nexent.ag_tool_info_t
SET params = (COALESCE(params::jsonb, '[]'::jsonb) || '[
  {
    "name": "rerank_method",
    "type": "string",
    "description": "Fusion rerank methods: doc_name, ontology_entity_enhance, ontology_rule_enhance, pipe-separated",
    "description_zh": "本体增强检索方式：文件名、实体、规则，可用竖线分隔组合",
    "default": "",
    "optional": true
  }
]'::jsonb)::json
WHERE source = 'local'
  AND delete_flag = 'N'
  AND name IN ('aidp_search', 'ind_aidp_search')
  AND (params IS NULL OR jsonb_typeof(params::jsonb) = 'array')
  AND NOT (COALESCE(params::jsonb, '[]'::jsonb) @> '[{"name":"rerank_method"}]'::jsonb);

UPDATE nexent.ag_tool_info_t
SET params = (COALESCE(params::jsonb, '[]'::jsonb) || '[
  {
    "name": "with_logic_chain",
    "type": "boolean",
    "description": "Return the retrieval trace graph",
    "description_zh": "返回检索溯源子图",
    "default": false,
    "optional": true
  }
]'::jsonb)::json
WHERE source = 'local'
  AND delete_flag = 'N'
  AND name IN ('aidp_search', 'ind_aidp_search')
  AND (params IS NULL OR jsonb_typeof(params::jsonb) = 'array')
  AND NOT (COALESCE(params::jsonb, '[]'::jsonb) @> '[{"name":"with_logic_chain"}]'::jsonb);

-- Source migration: v2.9.2_004_memory_checkpoint_and_drafts.sql
-- Source SHA-256: cffcfd8a7c1eaca35483122a0bf920d2d0d053d03da678f7f5b6083e657d4ba5

ALTER TABLE nexent.memory_dreaming_audit_t
    ADD COLUMN IF NOT EXISTS evidence_through timestamp without time zone;

COMMENT ON COLUMN nexent.memory_dreaming_audit_t.evidence_through IS
    'Exclusive input boundary of a completed Dreaming run. Pending evidence is recorded in its decisions.';

ALTER TABLE nexent.memory_dreaming_audit_t
    ADD COLUMN IF NOT EXISTS available_at timestamp,
    ADD COLUMN IF NOT EXISTS retry_count integer NOT NULL DEFAULT 0,
    ADD COLUMN IF NOT EXISTS draft jsonb;

CREATE TABLE IF NOT EXISTS nexent.memory_long_term_draft_t (
    draft_id bigserial PRIMARY KEY,
    tenant_id varchar(100) NOT NULL,
    scope varchar(10) NOT NULL CHECK (scope IN ('tenant', 'user')),
    subject_id varchar(100) NOT NULL,
    content text NOT NULL,
    revision varchar(32) NOT NULL,
    parent_version_id bigint
);

CREATE INDEX IF NOT EXISTS idx_memory_long_term_draft_scope
    ON nexent.memory_long_term_draft_t (tenant_id, scope, subject_id);

CREATE TABLE IF NOT EXISTS nexent.memory_dreaming_draft_batch_t (
    batch_id bigserial PRIMARY KEY,
    run_id bigint NOT NULL,
    stage integer NOT NULL,
    position integer NOT NULL,
    content text NOT NULL,
    evidence_ids bigint[] NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_memory_dreaming_draft_batch_run
    ON nexent.memory_dreaming_draft_batch_t (run_id, stage, position);

COMMENT ON COLUMN nexent.memory_dreaming_draft_batch_t.run_id IS
    'Dreaming audit run identifier. The application deletes batches when clearing the run or its history.';

-- Source migration: v2.9.2_004_normalize_custom_skill_source.sql
-- Source SHA-256: 533cad2735d45294dd50bab90779e3705d9be63cd1903ca4cf30a003c165b508

-- Normalize legacy Skill sources used by uploads, bundled installations and Agent imports.
UPDATE nexent.ag_skill_info_t
SET source = CASE source
    WHEN '自定义' THEN 'custom'
    WHEN '官方' THEN 'official'
    WHEN '导入' THEN 'import'
END
WHERE source IN ('自定义', '官方', '导入');

-- Source migration: v2.9.2_004_ops_compaction_outbox_retry.sql
-- Source SHA-256: c10e3e205ed6f79a448d947eb136152e7ad48d2390c54bb93afeaf0fcfedaee3

ALTER TABLE nexent.ops_compaction_outbox_t
    ADD COLUMN IF NOT EXISTS attempt_count INTEGER NOT NULL DEFAULT 0,
    ADD COLUMN IF NOT EXISTS next_attempt_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    ADD COLUMN IF NOT EXISTS quarantined_at TIMESTAMPTZ;

COMMENT ON COLUMN nexent.ops_compaction_outbox_t.attempt_count IS 'Delivery failures since the record was queued or released for replay';
COMMENT ON COLUMN nexent.ops_compaction_outbox_t.next_attempt_at IS 'First time the worker may attempt to deliver this record';
COMMENT ON COLUMN nexent.ops_compaction_outbox_t.quarantined_at IS 'Time automatic delivery stopped until an operator releases the record';

CREATE INDEX IF NOT EXISTS idx_ops_compaction_outbox_due
    ON nexent.ops_compaction_outbox_t (next_attempt_at, queued_at, tenant_id, run_id)
    WHERE quarantined_at IS NULL;

-- Source migration: v2.9.2_004_sandbox_proxy_confirmation.sql
-- Source SHA-256: 168831d6184d1a803222f320f9282be2726b40dbf7eb60318f7661bb72aea38c

-- Existing owners stay visible but cannot certify a revision until renewed.
ALTER TABLE nexent.sys_sandbox_proxy_lease_t
    ADD COLUMN IF NOT EXISTS confirmed_until TIMESTAMP;

ALTER TABLE nexent.sys_sandbox_proxy_lease_t
    ALTER COLUMN confirmed_until TYPE TIMESTAMP;

COMMENT ON COLUMN nexent.sys_sandbox_proxy_lease_t.confirmed_until IS
    'Conservative local forwarding deadline for a fully installed revision. NULL for partial or legacy receipts.';

-- Source migration: v2.9.2_005_custom_roles.sql
-- Source SHA-256: 19dbd6831af9bd2bc53431a58c2f4d6e118c235a0f872e03273b83cfc1d2bf5a

-- Custom roles and tenant-aware permissions.

BEGIN;

-- 1) Custom role table, its technical primary key and the custom-role code sequence.
-- role_record_id is the technical row identity; role_id is the role code the rest
-- of the system references (built-in short codes and R<number> for custom roles).
-- Built-in roles use the same empty-string tenant marker as role_permission_t
-- so joins between the two tables never miss rows on NULL vs '' mismatch.
CREATE TABLE IF NOT EXISTS nexent.role_tenant_t (
    role_record_id SERIAL PRIMARY KEY,
    role_id VARCHAR(30) NOT NULL,
    tenant_id VARCHAR(100) NOT NULL DEFAULT '',
    role_name VARCHAR(50) NOT NULL,
    description VARCHAR(200),
    is_builtin BOOLEAN NOT NULL DEFAULT FALSE,
    created_by VARCHAR(100),
    create_time TIMESTAMP(6) WITHOUT TIME ZONE DEFAULT NOW(),
    updated_by VARCHAR(100),
    update_time TIMESTAMP(6) WITHOUT TIME ZONE DEFAULT NOW(),
    delete_flag VARCHAR(1) NOT NULL DEFAULT 'N'
);
COMMENT ON TABLE nexent.role_tenant_t IS 'Built-in and tenant-defined roles.';
COMMENT ON COLUMN nexent.role_tenant_t.role_record_id IS 'Technical row identity, auto-increment primary key; never referenced by business code';
COMMENT ON COLUMN nexent.role_tenant_t.role_id IS 'Role code used across the system: a built-in code (SU, ADMIN, DEV, USER, OPS, ASSET_OWNER) or R<number> for a custom role. Uniqueness is enforced by the identity service layer.';
COMMENT ON COLUMN nexent.role_tenant_t.tenant_id IS 'Owning tenant ID; empty string for built-in roles, same marker as role_permission_t.tenant_id. The is_builtin <-> empty tenant invariant is enforced in the identity service layer.';
COMMENT ON COLUMN nexent.role_tenant_t.role_name IS 'Role display name, unique among the active roles of one tenant';
COMMENT ON COLUMN nexent.role_tenant_t.description IS 'What the role is for, shown when the role is assigned';
COMMENT ON COLUMN nexent.role_tenant_t.is_builtin IS 'Whether the role is built in; built-in roles cannot be edited or deleted';
COMMENT ON COLUMN nexent.role_tenant_t.created_by IS 'Creator ID, audit field';
COMMENT ON COLUMN nexent.role_tenant_t.create_time IS 'Creation time, audit field';
COMMENT ON COLUMN nexent.role_tenant_t.updated_by IS 'Last updater ID, audit field';
COMMENT ON COLUMN nexent.role_tenant_t.update_time IS 'Last update time, audit field';
COMMENT ON COLUMN nexent.role_tenant_t.delete_flag IS 'When deleted by user frontend, delete flag will be set to true, achieving soft delete effect. Optional values Y/N';
CREATE INDEX IF NOT EXISTS ix_role_tenant_t_tenant_active
    ON nexent.role_tenant_t (tenant_id, delete_flag);

CREATE SEQUENCE IF NOT EXISTS nexent.role_tenant_t_custom_role_id_seq;

-- Deployments that already ran an earlier revision of this migration created the
-- table with role_id as the primary key. Move the primary key to the technical
-- role_record_id column and keep role_id as the referenced role code.
ALTER TABLE nexent.role_tenant_t
    ADD COLUMN IF NOT EXISTS role_record_id INTEGER;
CREATE SEQUENCE IF NOT EXISTS nexent.role_tenant_t_role_record_id_seq;
ALTER TABLE nexent.role_tenant_t
    ALTER COLUMN role_record_id SET DEFAULT nextval('nexent.role_tenant_t_role_record_id_seq');
ALTER SEQUENCE nexent.role_tenant_t_role_record_id_seq OWNED BY nexent.role_tenant_t.role_record_id;
UPDATE nexent.role_tenant_t SET role_record_id = nextval('nexent.role_tenant_t_role_record_id_seq')
WHERE role_record_id IS NULL;
ALTER TABLE nexent.role_tenant_t ALTER COLUMN role_record_id SET NOT NULL;
ALTER TABLE nexent.role_tenant_t DROP CONSTRAINT IF EXISTS role_t_pkey;
ALTER TABLE nexent.role_tenant_t DROP CONSTRAINT IF EXISTS role_tenant_t_pkey;
DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'role_tenant_t_pkey' AND conrelid = 'nexent.role_tenant_t'::regclass
    ) THEN
        ALTER TABLE nexent.role_tenant_t ADD CONSTRAINT role_tenant_t_pkey PRIMARY KEY (role_record_id);
    END IF;
END
$$;
-- Role codes stay unique without a database unique constraint: the identity
-- service layer rejects duplicates under a tenant advisory lock.
CREATE INDEX IF NOT EXISTS ix_role_tenant_t_role_id ON nexent.role_tenant_t (role_id);

INSERT INTO nexent.role_tenant_t (role_id, tenant_id, role_name, description, is_builtin, delete_flag)
SELECT seed.role_id, seed.tenant_id, seed.role_name, seed.description, seed.is_builtin, seed.delete_flag
FROM (VALUES
    ('SU', '', '超级管理员', '平台最高权限，负责租户与全局系统管理', TRUE, 'N'),
    ('ADMIN', '', '管理员', '租户管理员，管理本租户成员、资产与配置', TRUE, 'N'),
    ('DEV', '', '开发者', '开发者，创建与调试智能体、知识库等资产', TRUE, 'N'),
    ('USER', '', '普通用户', '普通用户，使用被授权的智能体与资源', TRUE, 'N'),
    ('OPS', '', '运维人员', '运维人员，查看运维监控与系统运行状态，并可刷新监控数据', TRUE, 'N'),
    ('ASSET_OWNER', '', '资产所有者', '资产所有者，管理自己创建的资产', TRUE, 'N')
) AS seed(role_id, tenant_id, role_name, description, is_builtin, delete_flag)
WHERE NOT EXISTS (
    SELECT 1 FROM nexent.role_tenant_t existing WHERE existing.role_id = seed.role_id
);

-- Deployments that already ran an earlier revision of this migration seeded
-- built-in roles with NULL; converge them onto the empty-string marker.
UPDATE nexent.role_tenant_t SET tenant_id = '' WHERE is_builtin AND tenant_id IS NULL;
ALTER TABLE nexent.role_tenant_t ALTER COLUMN tenant_id SET DEFAULT '';
ALTER TABLE nexent.role_tenant_t ALTER COLUMN tenant_id SET NOT NULL;

-- 2) Permission points become tenant-aware; resource points are rewritten from the catalog.
ALTER TABLE nexent.role_permission_t
    ADD COLUMN IF NOT EXISTS tenant_id VARCHAR(100) NOT NULL DEFAULT '';

COMMENT ON COLUMN nexent.role_permission_t.tenant_id IS 'Tenant for custom grants, empty for built-in grants.';

DELETE FROM nexent.role_permission_t
WHERE permission_category = 'RESOURCE' AND tenant_id = ''
  AND user_role IN ('SU', 'ADMIN', 'DEV', 'USER', 'OPS', 'ASSET_OWNER');

INSERT INTO nexent.role_permission_t (user_role, permission_category, permission_type, permission_subtype, tenant_id)
VALUES
    ('ADMIN','RESOURCE','model','use',''),
    ('ADMIN','RESOURCE','kb','view',''),
    ('ADMIN','RESOURCE','kb','create',''),
    ('ADMIN','RESOURCE','kb','edit',''),
    ('ADMIN','RESOURCE','kb','delete',''),
    ('ADMIN','RESOURCE','kb','full_scope',''),
    ('ADMIN','RESOURCE','agent','view',''),
    ('ADMIN','RESOURCE','agent','create',''),
    ('ADMIN','RESOURCE','agent','edit',''),
    ('ADMIN','RESOURCE','agent','delete',''),
    ('ADMIN','RESOURCE','agent','full_scope',''),
    ('ADMIN','RESOURCE','model','view',''),
    ('ADMIN','RESOURCE','model','create',''),
    ('ADMIN','RESOURCE','model','edit',''),
    ('ADMIN','RESOURCE','model','delete',''),
    ('ADMIN','RESOURCE','model','full_scope',''),
    ('ADMIN','RESOURCE','mem.tenant','view',''),
    ('ADMIN','RESOURCE','mem.tenant','create',''),
    ('ADMIN','RESOURCE','mem.tenant','edit',''),
    ('ADMIN','RESOURCE','mem.tenant','delete',''),
    ('ADMIN','RESOURCE','evaluation','view',''),
    ('ADMIN','RESOURCE','evaluation','create',''),
    ('ADMIN','RESOURCE','evaluation','edit',''),
    ('ADMIN','RESOURCE','evaluation','delete',''),
    ('ADMIN','RESOURCE','evaluation','full_scope',''),
    ('ADMIN','RESOURCE','agent_market','view',''),
    ('ADMIN','RESOURCE','agent_market','create',''),
    ('ADMIN','RESOURCE','agent_market','edit',''),
    ('ADMIN','RESOURCE','agent_market','delete',''),
    ('ADMIN','RESOURCE','agent_market','full_scope',''),
    ('ADMIN','RESOURCE','agent_market','audit',''),
    ('ADMIN','RESOURCE','mcp_market','view',''),
    ('ADMIN','RESOURCE','mcp_market','create',''),
    ('ADMIN','RESOURCE','mcp_market','edit',''),
    ('ADMIN','RESOURCE','mcp_market','delete',''),
    ('ADMIN','RESOURCE','mcp_market','full_scope',''),
    ('ADMIN','RESOURCE','mcp_market','audit',''),
    ('ADMIN','RESOURCE','mcp','view',''),
    ('ADMIN','RESOURCE','mcp','create',''),
    ('ADMIN','RESOURCE','mcp','edit',''),
    ('ADMIN','RESOURCE','mcp','delete',''),
    ('ADMIN','RESOURCE','mcp','full_scope',''),
    ('ADMIN','RESOURCE','skill_market','view',''),
    ('ADMIN','RESOURCE','skill_market','create',''),
    ('ADMIN','RESOURCE','skill_market','edit',''),
    ('ADMIN','RESOURCE','skill_market','delete',''),
    ('ADMIN','RESOURCE','skill_market','full_scope',''),
    ('ADMIN','RESOURCE','skill_market','audit',''),
    ('ADMIN','RESOURCE','skill','view',''),
    ('ADMIN','RESOURCE','skill','create',''),
    ('ADMIN','RESOURCE','skill','edit',''),
    ('ADMIN','RESOURCE','skill','delete',''),
    ('ADMIN','RESOURCE','skill','full_scope',''),
    ('ADMIN','RESOURCE','tag_library','view',''),
    ('ADMIN','RESOURCE','tag_library','create',''),
    ('ADMIN','RESOURCE','tag_library','edit',''),
    ('ADMIN','RESOURCE','tag_library','delete',''),
    ('ADMIN','RESOURCE','tag_library','full_scope',''),
    ('ADMIN','RESOURCE','user','view',''),
    ('ADMIN','RESOURCE','user','full_scope',''),
    ('ADMIN','RESOURCE','api_key','view',''),
    ('ADMIN','RESOURCE','api_key','create',''),
    ('ADMIN','RESOURCE','api_key','edit',''),
    ('ADMIN','RESOURCE','api_key','delete',''),
    ('ADMIN','RESOURCE','api_key','full_scope',''),
    ('ADMIN','RESOURCE','group','view',''),
    ('ADMIN','RESOURCE','group','full_scope',''),
    ('ADMIN','RESOURCE','tenant.invite','view',''),
    ('ADMIN','RESOURCE','tenant.invite','create',''),
    ('ADMIN','RESOURCE','tenant.invite','edit',''),
    ('ADMIN','RESOURCE','tenant.invite','delete',''),
    ('ADMIN','RESOURCE','tenant.invite','full_scope',''),
    -- Legacy read paths query role_permission_t directly without the SDK
    -- super-admin bypass; keep the pre-catalog capacity grants for ADMIN/SU.
    ('ADMIN','RESOURCE','kb.capacity','read',''),
    ('ADMIN','RESOURCE','kb.capacity','manage',''),
    ('SU','RESOURCE','kb.capacity','read',''),
    ('SU','RESOURCE','kb.capacity','manage',''),
    ('SU','RESOURCE','agent','create',''),
    ('SU','RESOURCE','skill','create',''),
    ('DEV','RESOURCE','model','use',''),
    ('DEV','RESOURCE','kb','view',''),
    ('DEV','RESOURCE','kb','create',''),
    ('DEV','RESOURCE','kb','edit',''),
    ('DEV','RESOURCE','kb','delete',''),
    ('DEV','RESOURCE','agent','view',''),
    ('DEV','RESOURCE','agent','create',''),
    ('DEV','RESOURCE','agent','edit',''),
    ('DEV','RESOURCE','agent','delete',''),
    ('DEV','RESOURCE','model','view',''),
    ('DEV','RESOURCE','evaluation','view',''),
    ('DEV','RESOURCE','evaluation','create',''),
    ('DEV','RESOURCE','evaluation','edit',''),
    ('DEV','RESOURCE','evaluation','delete',''),
    ('DEV','RESOURCE','agent_market','view',''),
    ('DEV','RESOURCE','agent_market','create',''),
    ('DEV','RESOURCE','agent_market','edit',''),
    ('DEV','RESOURCE','agent_market','delete',''),
    ('DEV','RESOURCE','mcp_market','view',''),
    ('DEV','RESOURCE','mcp_market','create',''),
    ('DEV','RESOURCE','mcp_market','edit',''),
    ('DEV','RESOURCE','mcp_market','delete',''),
    ('DEV','RESOURCE','mcp','view',''),
    ('DEV','RESOURCE','mcp','create',''),
    ('DEV','RESOURCE','mcp','edit',''),
    ('DEV','RESOURCE','mcp','delete',''),
    ('DEV','RESOURCE','skill_market','view',''),
    ('DEV','RESOURCE','skill_market','create',''),
    ('DEV','RESOURCE','skill_market','edit',''),
    ('DEV','RESOURCE','skill_market','delete',''),
    ('DEV','RESOURCE','skill','view',''),
    ('DEV','RESOURCE','skill','create',''),
    ('DEV','RESOURCE','skill','edit',''),
    ('DEV','RESOURCE','skill','delete',''),
    ('DEV','RESOURCE','tag_library','view',''),
    ('DEV','RESOURCE','user','view',''),
    ('DEV','RESOURCE','group','view',''),
    ('USER','RESOURCE','model','use',''),
    ('USER','RESOURCE','kb','view',''),
    ('USER','RESOURCE','kb','create',''),
    ('USER','RESOURCE','kb','edit',''),
    ('USER','RESOURCE','kb','delete',''),
    ('USER','RESOURCE','agent','view',''),
    ('USER','RESOURCE','model','view',''),
    ('USER','RESOURCE','agent_market','view',''),
    ('USER','RESOURCE','mcp_market','view',''),
    ('USER','RESOURCE','mcp_market','create',''),
    ('USER','RESOURCE','mcp_market','edit',''),
    ('USER','RESOURCE','mcp_market','delete',''),
    ('USER','RESOURCE','mcp','view',''),
    ('USER','RESOURCE','mcp','create',''),
    ('USER','RESOURCE','mcp','edit',''),
    ('USER','RESOURCE','mcp','delete',''),
    ('USER','RESOURCE','skill','view',''),
    ('USER','RESOURCE','tag_library','view',''),
    ('USER','RESOURCE','user','view',''),
    ('USER','RESOURCE','group','view',''),
    ('OPS','RESOURCE','agent','view',''),
    ('OPS','RESOURCE','model','view',''),
    ('OPS','RESOURCE','mcp','view',''),
    ('OPS','RESOURCE','skill','view',''),
    ('OPS','RESOURCE','tag_library','view',''),
    ('OPS','RESOURCE','user','view',''),
    ('OPS','RESOURCE','api_key','view',''),
    ('OPS','RESOURCE','group','view',''),
    ('OPS','RESOURCE','tenant.invite','view',''),
    ('ASSET_OWNER','RESOURCE','model','use',''),
    ('ASSET_OWNER','RESOURCE','kb','view',''),
    ('ASSET_OWNER','RESOURCE','kb','create',''),
    ('ASSET_OWNER','RESOURCE','kb','edit',''),
    ('ASSET_OWNER','RESOURCE','kb','delete',''),
    ('ASSET_OWNER','RESOURCE','kb','full_scope',''),
    ('ASSET_OWNER','RESOURCE','agent','view',''),
    ('ASSET_OWNER','RESOURCE','agent','create',''),
    ('ASSET_OWNER','RESOURCE','agent','edit',''),
    ('ASSET_OWNER','RESOURCE','agent','delete',''),
    ('ASSET_OWNER','RESOURCE','agent','full_scope',''),
    ('ASSET_OWNER','RESOURCE','model','view',''),
    ('ASSET_OWNER','RESOURCE','model','create',''),
    ('ASSET_OWNER','RESOURCE','model','edit',''),
    ('ASSET_OWNER','RESOURCE','model','delete',''),
    ('ASSET_OWNER','RESOURCE','model','full_scope',''),
    ('ASSET_OWNER','RESOURCE','mem.tenant','view',''),
    ('ASSET_OWNER','RESOURCE','mem.tenant','edit',''),
    ('ASSET_OWNER','RESOURCE','evaluation','view',''),
    ('ASSET_OWNER','RESOURCE','evaluation','create',''),
    ('ASSET_OWNER','RESOURCE','evaluation','edit',''),
    ('ASSET_OWNER','RESOURCE','evaluation','delete',''),
    ('ASSET_OWNER','RESOURCE','evaluation','full_scope',''),
    ('ASSET_OWNER','RESOURCE','agent_market','view',''),
    ('ASSET_OWNER','RESOURCE','mcp_market','view',''),
    ('ASSET_OWNER','RESOURCE','mcp_market','create',''),
    ('ASSET_OWNER','RESOURCE','mcp_market','edit',''),
    ('ASSET_OWNER','RESOURCE','mcp_market','delete',''),
    ('ASSET_OWNER','RESOURCE','mcp','view',''),
    ('ASSET_OWNER','RESOURCE','mcp','create',''),
    ('ASSET_OWNER','RESOURCE','mcp','edit',''),
    ('ASSET_OWNER','RESOURCE','mcp','delete',''),
    ('ASSET_OWNER','RESOURCE','mcp','full_scope',''),
    ('ASSET_OWNER','RESOURCE','skill_market','view',''),
    ('ASSET_OWNER','RESOURCE','skill','view',''),
    ('ASSET_OWNER','RESOURCE','skill','create',''),
    ('ASSET_OWNER','RESOURCE','skill','edit',''),
    ('ASSET_OWNER','RESOURCE','skill','delete',''),
    ('ASSET_OWNER','RESOURCE','skill','full_scope',''),
    ('ASSET_OWNER','RESOURCE','tag_library','view',''),
    ('ASSET_OWNER','RESOURCE','tag_library','create',''),
    ('ASSET_OWNER','RESOURCE','tag_library','edit',''),
    ('ASSET_OWNER','RESOURCE','tag_library','delete',''),
    ('ASSET_OWNER','RESOURCE','user','view',''),
    ('ASSET_OWNER','RESOURCE','group','view',''),
    ('ADMIN','RESOURCE','kb.groups','read',''),
    ('ADMIN','RESOURCE','kb.groups','update',''),
    ('ADMIN','RESOURCE','kb.groups','delete',''),
    ('ADMIN','RESOURCE','mem.provider','read',''),
    ('ADMIN','RESOURCE','mem.provider','create',''),
    ('ADMIN','RESOURCE','mem.provider','update',''),
    ('ADMIN','RESOURCE','mem.provider','delete',''),
    ('DEV','RESOURCE','kb.groups','read',''),
    ('DEV','RESOURCE','kb.groups','update',''),
    ('DEV','RESOURCE','kb.groups','delete',''),
    ('OPS','RESOURCE','ops.dashboard','read',''),
    ('OPS','RESOURCE','ops.dashboard','create',''),
    ('OPS','RESOURCE','ops.dashboard','update',''),
    ('OPS','RESOURCE','ops.dashboard','delete',''),
    ('OPS','RESOURCE','resource.inventory','read','');

COMMIT;

-- Source migration: v2.9.2_005_trajectory_ttft_samples.sql
-- Source SHA-256: 113d78f199abad82746c59e445a9365bc7bd3021f31025c7c14c01673d7189d5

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

-- Source migration: v2.9.2_006_memory_full_scope_seed.sql
-- Source SHA-256: 5a51bf8df944bcc0adf5485c75218e31afac7a05123798d755a567b3c49ac2d4

-- The memory resource gained the full_scope point after the built-in role
-- seeds were written. Backfill it for ADMIN so the administrator keeps
-- whole-catalog access. ASSET_OWNER intentionally only holds view/edit on
-- tenant memory; granting full_scope without create/delete would advertise
-- a select-all state the role does not actually have.
-- Idempotent: the NOT EXISTS guard makes re-runs a no-op.

BEGIN;

INSERT INTO nexent.role_permission_t (user_role, permission_category, permission_type, permission_subtype, tenant_id)
SELECT seed.user_role, 'RESOURCE', 'mem.tenant', 'full_scope', ''
FROM (VALUES ('ADMIN')) AS seed(user_role)
WHERE NOT EXISTS (
    SELECT 1 FROM nexent.role_permission_t existing
    WHERE existing.user_role = seed.user_role
      AND existing.permission_category = 'RESOURCE'
      AND existing.permission_type = 'mem.tenant'
      AND existing.permission_subtype = 'full_scope'
      AND existing.tenant_id = ''
);

COMMIT;

-- Source migration: v2.9.2_007_resource_grant_migration.sql
-- Source SHA-256: b4c9ee245e59aada32a40375ce3c79ece63d59474da59a64273c66e50fe745c3

-- The permission migration creates the table and seeds model defaults.
CREATE INDEX IF NOT EXISTS idx_resource_grant_resource
    ON nexent.resource_grant_t (tenant_id, resource_type, resource_id);
CREATE INDEX IF NOT EXISTS idx_resource_grant_group
    ON nexent.resource_grant_t (tenant_id, group_id);

DO $resource_grants$
DECLARE
    marker_id CONSTANT text := '__once_tenant_resource_grants_v1';
    migration_actor CONSTANT text := 'migration:resource-grants';
BEGIN
    -- Claim the one-time transfer in the same transaction as the grant writes.
    INSERT INTO nexent.schema_migrations (migration_id, checksum)
    VALUES (marker_id, 'one-shot-v1')
    ON CONFLICT (migration_id) DO NOTHING;
    IF FOUND THEN
        -- Preserve the original owner when legacy grants have no creator.
        WITH owners AS (
            SELECT tenant_id, 'mcp' AS resource_type, mcp_id::text AS resource_id, user_id AS owner_id
            FROM nexent.mcp_record_t
            WHERE delete_flag = 'N' AND COALESCE(created_by, '') = ''
            UNION ALL
            SELECT tenant_id, 'aidp_kb', kb_id, owner_user_id
            FROM nexent.aidp_kb_permission_t
            WHERE delete_flag = 'N' AND COALESCE(created_by, '') = ''
        )
        UPDATE nexent.resource_grant_t AS g
        SET created_by = owners.owner_id, updated_by = migration_actor, update_time = CURRENT_TIMESTAMP
        FROM owners
        WHERE g.tenant_id = owners.tenant_id AND g.resource_type = owners.resource_type
          AND g.resource_id = owners.resource_id AND g.delete_flag = 'N'
          AND g.created_by = '' AND g.updated_by = '' AND owners.owner_id <> '';

        -- On the first upgrade from develop, the current legacy fields supersede
        -- the grants seeded when the permission table was originally created.
        WITH resources AS (
            SELECT tenant_id, 'kb' AS kind, index_name AS key, created_by AS owner_id, to_jsonb(k) AS data
            FROM nexent.knowledge_record_t k
            UNION ALL
            SELECT tenant_id, 'aidp_kb', kb_id, COALESCE(NULLIF(created_by, ''), owner_user_id), to_jsonb(a)
            FROM nexent.aidp_kb_permission_t a
            UNION ALL
            SELECT tenant_id, 'agent', agent_id::text, created_by, to_jsonb(a)
            FROM nexent.ag_tenant_agent_t a
            UNION ALL
            SELECT tenant_id, 'mcp', mcp_id::text, COALESCE(NULLIF(created_by, ''), user_id), to_jsonb(m)
            FROM nexent.mcp_record_t m
            UNION ALL
            SELECT tenant_id, 'skill', skill_id::text, created_by, to_jsonb(s)
            FROM nexent.ag_skill_info_t s
        ), legacy AS (
            SELECT tenant_id, kind, key, COALESCE(owner_id, '') AS owner_id,
                   data->>'version_no' AS version_no,
                   data->>'delete_flag' AS deleted, data->>'group_ids' AS groups,
                   UPPER(COALESCE(NULLIF(btrim(data->>'ingroup_permission'), ''), 'READ_ONLY')) AS permission
            FROM resources
            WHERE tenant_id IS NOT NULL AND key IS NOT NULL AND data ? 'group_ids'
        ), desired AS (
            SELECT l.tenant_id, l.kind, l.key, 'groups' AS scope, grp.group_id,
                   CASE WHEN bool_or(l.permission = 'EDIT') THEN 'edit' ELSE 'view' END AS action,
                   min(l.owner_id) AS owner_id
            FROM legacy l
            CROSS JOIN LATERAL regexp_split_to_table(btrim(l.groups, '[]'), ',') AS token(value)
            JOIN nexent.tenant_group_info_t grp ON grp.tenant_id = l.tenant_id AND grp.delete_flag = 'N'
                AND grp.group_id = CASE WHEN btrim(token.value, ' "') ~ '^[0-9]{1,10}$'
                                        THEN btrim(token.value, ' "')::bigint END
            WHERE l.deleted = 'N' AND l.permission IN ('READ_ONLY', 'EDIT')
              -- Only the draft defines access. Keep snapshots in legacy so
              -- retired can also revoke grants imported for a missing draft.
              AND (l.kind <> 'agent' OR l.version_no = '0')
            GROUP BY l.tenant_id, l.kind, l.key, grp.group_id
            UNION ALL
            SELECT tenant_id, kind, key, 'all', NULL, 'edit', owner_id
            FROM legacy
            WHERE kind = 'mcp' AND deleted = 'N' AND groups IS NULL AND permission IN ('READ_ONLY', 'EDIT')
        ), retired AS (
            UPDATE nexent.resource_grant_t g
            SET delete_flag = 'Y', updated_by = migration_actor, update_time = CURRENT_TIMESTAMP
            FROM legacy l
            WHERE (g.tenant_id, g.resource_type, g.resource_id) = (l.tenant_id, l.kind, l.key)
              AND g.delete_flag = 'N' AND NOT EXISTS (
                  SELECT 1 FROM desired d
                  WHERE (d.tenant_id, d.kind, d.key, d.scope, d.action) =
                        (g.tenant_id, g.resource_type, g.resource_id, g.scope, g.action)
                    AND d.group_id IS NOT DISTINCT FROM g.group_id
              )
        )
        INSERT INTO nexent.resource_grant_t
            (tenant_id, resource_type, resource_id, scope, group_id, action, created_by, updated_by)
        SELECT d.tenant_id, d.kind, d.key, d.scope, d.group_id, d.action, d.owner_id, migration_actor
        FROM desired d
        WHERE NOT EXISTS (
            SELECT 1 FROM nexent.resource_grant_t g
            WHERE (g.tenant_id, g.resource_type, g.resource_id, g.scope, g.action) =
                  (d.tenant_id, d.kind, d.key, d.scope, d.action)
              AND g.group_id IS NOT DISTINCT FROM d.group_id AND g.delete_flag = 'N'
        );

        -- Move the original defaults to their owning tenants unless a tenant
        -- grant or revocation already exists.
        UPDATE nexent.resource_grant_t AS legacy
        SET tenant_id = model.tenant_id, updated_by = migration_actor, update_time = CURRENT_TIMESTAMP
        FROM nexent.model_record_t AS model
        WHERE model.tenant_id <> '' AND model.delete_flag = 'N'
          AND legacy.resource_type = 'model' AND legacy.resource_id = model.model_id::text
          AND legacy.tenant_id = '' AND legacy.scope = 'all' AND legacy.action = 'use'
          AND legacy.group_id IS NULL AND legacy.delete_flag = 'N'
          AND legacy.created_by = '' AND legacy.updated_by = ''
          AND NOT EXISTS (
              SELECT 1 FROM nexent.resource_grant_t AS current_grant
              WHERE current_grant.resource_type = 'model' AND current_grant.resource_id = legacy.resource_id
                AND current_grant.tenant_id = model.tenant_id
          );

        -- Develop did not write grants when registering new models. Backfill
        -- only active models with no history in either the old or current scope.
        INSERT INTO nexent.resource_grant_t
            (tenant_id, resource_type, resource_id, scope, action, created_by, updated_by)
        SELECT COALESCE(model.tenant_id, ''), 'model', model.model_id::text, 'all', 'use',
               COALESCE(model.created_by, ''), COALESCE(model.updated_by, '')
        FROM nexent.model_record_t AS model
        WHERE model.delete_flag = 'N'
          AND NOT EXISTS (
              SELECT 1 FROM nexent.resource_grant_t AS g
              WHERE g.tenant_id IN ('', COALESCE(model.tenant_id, ''))
                AND g.resource_type = 'model' AND g.resource_id = model.model_id::text
          );
    END IF;

    -- Remove regenerated defaults even on replay. Global models have no tenant.
    UPDATE nexent.resource_grant_t AS legacy
    SET delete_flag = 'Y', updated_by = migration_actor, update_time = CURRENT_TIMESTAMP
    FROM nexent.model_record_t AS model
    WHERE model.tenant_id <> ''
      AND legacy.resource_type = 'model' AND legacy.resource_id = model.model_id::text
      AND legacy.tenant_id = '' AND legacy.scope = 'all' AND legacy.action = 'use'
      AND legacy.group_id IS NULL AND legacy.delete_flag = 'N'
      AND legacy.created_by = '' AND legacy.updated_by = '';
END
$resource_grants$;

-- Source migration: v2.10_021_tool_display_text.sql
-- Source SHA-256: fc3d1d44d26e8cbebf1249fd9e66ebc757fe026a63ed438262fae7e90bd7ccf6

-- Tool display text: human-facing names and descriptions, isolated from model-facing text.
-- Global seed rows (tool_name) serve built-in local tools across all tenants; tenant-level
-- rows (tool_id) store MCP manual edits and captured protocol titles. Exactly one of
-- tool_id / tool_name is non-null per row (enforced by the service layer and idempotent SQL).
CREATE TABLE IF NOT EXISTS nexent.ag_tool_display_text_t (
    tool_display_text_id SERIAL PRIMARY KEY NOT NULL,
    tool_id INTEGER,
    tool_name VARCHAR(100),
    locale VARCHAR(10) NOT NULL,
    display_name VARCHAR(100),
    display_description VARCHAR(500),
    name_source VARCHAR(30),
    description_source VARCHAR(30),
    create_time TIMESTAMP WITHOUT TIME ZONE DEFAULT CURRENT_TIMESTAMP,
    update_time TIMESTAMP WITHOUT TIME ZONE DEFAULT CURRENT_TIMESTAMP,
    created_by VARCHAR(100),
    updated_by VARCHAR(100),
    delete_flag VARCHAR(1) DEFAULT 'N'
);

COMMENT ON COLUMN nexent.ag_tool_display_text_t.tool_display_text_id IS 'Technical primary key, auto-increment';
COMMENT ON COLUMN nexent.ag_tool_display_text_t.tool_id IS 'Logical reference to ag_tool_info_t.tool_id for tenant-level manual/protocol rows; null for global seed rows. Exactly one of tool_id/tool_name is non-null';
COMMENT ON COLUMN nexent.ag_tool_display_text_t.tool_name IS 'Tool identifier for global seed rows (built-in local tools, matched by name, not tenant-bound); null for tenant-level rows. Exactly one of tool_id/tool_name is non-null';
COMMENT ON COLUMN nexent.ag_tool_display_text_t.locale IS 'Display locale, limited to zh or en in this release';
COMMENT ON COLUMN nexent.ag_tool_display_text_t.display_name IS 'Human-facing display name; null means not provided and the reader falls back';
COMMENT ON COLUMN nexent.ag_tool_display_text_t.display_description IS 'Human-facing display description (max 500 chars); null means not provided and the reader falls back';
COMMENT ON COLUMN nexent.ag_tool_display_text_t.name_source IS 'Origin of the display name: manual (user edit), seed (built-in migration seed), protocol (captured MCP title); null when no name is stored';
COMMENT ON COLUMN nexent.ag_tool_display_text_t.description_source IS 'Origin of the display description: manual (user edit) or seed (built-in migration seed); null when no description is stored. Protocol titles never set a description';
COMMENT ON COLUMN nexent.ag_tool_display_text_t.create_time IS 'Creation time';
COMMENT ON COLUMN nexent.ag_tool_display_text_t.update_time IS 'Last update time';
COMMENT ON COLUMN nexent.ag_tool_display_text_t.created_by IS 'Creating user or system actor';
COMMENT ON COLUMN nexent.ag_tool_display_text_t.updated_by IS 'Last updating user or system actor';
COMMENT ON COLUMN nexent.ag_tool_display_text_t.delete_flag IS 'Soft-delete marker, Y/N, default N';

-- Business indexes are non-unique per repository policy; active-row uniqueness is enforced
-- by the service layer (advisory lock) and the idempotent seed insert below.
CREATE INDEX IF NOT EXISTS idx_tool_display_text_tool_locale_active
    ON nexent.ag_tool_display_text_t (tool_id, locale, delete_flag);
CREATE INDEX IF NOT EXISTS idx_tool_display_text_name_locale_active
    ON nexent.ag_tool_display_text_t (tool_name, locale, delete_flag);

-- Built-in tool display seeds (zh/en names and descriptions). Idempotent: re-running the
-- migration inserts only rows whose (tool_name, locale) active row is still missing.
INSERT INTO nexent.ag_tool_display_text_t
    (tool_name, locale, display_name, display_description, name_source, description_source, created_by, updated_by)
SELECT v.tool_name, v.locale, v.display_name, v.display_description, 'seed', 'seed', 'system', 'system'
FROM (VALUES
    ('aidp_search', 'zh', 'AIDP 知识库检索', '按向量、全文、图谱或组合方式检索 AIDP 知识库，返回可引用的文本、表格和图片结果。'),
    ('aidp_search', 'en', 'AIDP Knowledge Search', 'Search AIDP knowledge bases with vector, full-text, graph or combined retrieval and return citable text, tables and images.'),
    ('analyze_audio', 'zh', '音频理解', '使用视频理解模型根据你的问题理解音频，返回音频分析结果。'),
    ('analyze_audio', 'en', 'Analyze Audio', 'Understand audio with the configured video understanding model and return analysis results for your question.'),
    ('analyze_image', 'zh', '图像理解', '使用图片理解模型根据你的提示词理解图像，返回图像描述。'),
    ('analyze_image', 'en', 'Analyze Image', 'Understand images with the configured image understanding model and return descriptions based on your prompt.'),
    ('analyze_text_file', 'zh', '文本文件分析', '从文本文件提取内容，并根据你的问题使用大语言模型进行分析。'),
    ('analyze_text_file', 'en', 'Analyze Text File', 'Extract content from text files and analyze it with a large language model based on your question.'),
    ('analyze_video', 'zh', '视频理解', '使用视频理解模型根据你的问题理解视频，返回视频分析结果。'),
    ('analyze_video', 'en', 'Analyze Video', 'Understand video with the configured video understanding model and return analysis results for your question.'),
    ('create_directory', 'zh', '创建目录', '在工作区创建目录；目标目录已存在时保持原状。'),
    ('create_directory', 'en', 'Create Directory', 'Create a workspace directory; an existing directory is left unchanged.'),
    ('create_file', 'zh', '创建文件', '在工作区创建文件并写入内容；父目录不存在时自动创建。'),
    ('create_file', 'en', 'Create File', 'Create a workspace file and write content to it; missing parent directories are created automatically.'),
    ('datamate_search', 'zh', 'DataMate 知识库检索', '在 DataMate 知识库中搜索，返回与你的查询最相关的结果。'),
    ('datamate_search', 'en', 'DataMate Knowledge Search', 'Search the DataMate knowledge base and return the most relevant results for your query.'),
    ('deepseek_search', 'zh', 'DeepSeek 网页搜索', '使用 DeepSeek 检索公开网页，获取实时信息并返回可引用的来源。'),
    ('deepseek_search', 'en', 'DeepSeek Web Search', 'Search public webpages with DeepSeek for current information and return citable sources.'),
    ('delete_directory', 'zh', '删除目录', '永久删除工作区目录及其全部内容，此操作不可恢复。'),
    ('delete_directory', 'en', 'Delete Directory', 'Permanently delete a workspace directory and all its contents. This cannot be undone.'),
    ('delete_file', 'zh', '删除文件', '删除单个工作区文件。此操作不可恢复，也不会删除目录。'),
    ('delete_file', 'en', 'Delete File', 'Delete one workspace file. This cannot be undone and does not delete directories.'),
    ('dify_search', 'zh', 'Dify 知识库检索', '在 Dify 知识库中搜索，返回与你的查询最相关的结果。'),
    ('dify_search', 'en', 'Dify Knowledge Search', 'Search a Dify knowledge base and return the most relevant results for your query.'),
    ('download_from_s3', 'zh', '从 S3 下载', '将已授权的 S3/MinIO 对象下载到本轮隔离工作区，返回供文件工具使用的本地路径。'),
    ('download_from_s3', 'en', 'Download from S3', 'Download an authorized S3/MinIO object into the run workspace and return a local path for file tools.'),
    ('exa_search', 'zh', 'Exa 网页搜索', '使用 Exa 进行互联网搜索，返回与你的查询最相关的结果。'),
    ('exa_search', 'en', 'Exa Web Search', 'Search the internet with Exa and return the most relevant results for your query.'),
    ('get_email', 'zh', '获取邮件', '获取邮件，支持按时间范围和发件人筛选。'),
    ('get_email', 'en', 'Get Email', 'Get emails from the mail server, filtered by time range and sender.'),
    ('haotian_search', 'zh', 'Haotian 知识库检索', '在 Haotian 外部知识库中检索，返回与你的查询最相关的结果。'),
    ('haotian_search', 'en', 'Haotian Knowledge Search', 'Search Haotian external knowledge bases and return the most relevant results for your query.'),
    ('idata_search', 'zh', 'iData 知识库检索', '在 iData 知识库中搜索，返回与你的查询最相关的结果。'),
    ('idata_search', 'en', 'iData Knowledge Search', 'Search the iData knowledge base and return the most relevant results for your query.'),
    ('ind_aidp_search', 'zh', '独立 AIDP 检索', '检索独立配置的 AIDP 知识库，每次调用可传入不同的 kds_list。'),
    ('ind_aidp_search', 'en', 'Independent AIDP Search', 'Search independently configured AIDP knowledge bases; each call can pass a different kds_list.'),
    ('knowledge_base_search', 'zh', '知识库检索', '执行本地知识库检索并返回最相关的结果。'),
    ('knowledge_base_search', 'en', 'Knowledge Base Search', 'Search the local knowledge base and return the most relevant results.'),
    ('linkup_search', 'zh', 'Linkup 网页搜索', '使用 Linkup API 进行搜索，返回与你的查询最相关的结果。'),
    ('linkup_search', 'en', 'Linkup Web Search', 'Search with the Linkup API and return the most relevant results for your query.'),
    ('list_directory', 'zh', '列出目录', '以树形结构列出工作区目录内容及文件元数据。'),
    ('list_directory', 'en', 'List Directory', 'List workspace directory contents as a tree with file metadata.'),
    ('move_item', 'zh', '移动文件/目录', '移动工作区文件或目录；目标父目录不存在时自动创建，目标已存在时不会覆盖。'),
    ('move_item', 'en', 'Move Item', 'Move a workspace file or directory; missing destination parents are created and existing targets are not overwritten.'),
    ('mssql_database', 'zh', 'SQL Server 数据库', '在 Microsoft SQL Server 数据库上执行 SQL 查询，支持参数绑定和安全控制。'),
    ('mssql_database', 'en', 'SQL Server Database', 'Execute SQL queries on a Microsoft SQL Server database with parameter binding and safety controls.'),
    ('mysql_database', 'zh', 'MySQL 数据库', '在 MySQL 数据库上执行 SQL 查询，支持参数绑定和安全控制。'),
    ('mysql_database', 'en', 'MySQL Database', 'Execute SQL queries on a MySQL database with parameter binding and safety controls.'),
    ('parallel_executor', 'zh', '并行执行', '并行执行多个互不依赖的工具或子智能体调用；有依赖的调用须串行执行。'),
    ('parallel_executor', 'en', 'Parallel Executor', 'Run independent tools or sub-agents in parallel; dependent calls must run sequentially.'),
    ('postgres_database', 'zh', 'PostgreSQL 数据库', '在 PostgreSQL 数据库上执行 SQL 查询，支持参数绑定和安全控制。'),
    ('postgres_database', 'en', 'PostgreSQL Database', 'Execute SQL queries on a PostgreSQL database with parameter binding and safety controls.'),
    ('ragflow_search', 'zh', 'RAGFlow 知识库检索', '在 RAGFlow 知识库中搜索，返回与你的查询最相关的结果。'),
    ('ragflow_search', 'en', 'RAGFlow Knowledge Search', 'Search a RAGFlow knowledge base and return the most relevant results for your query.'),
    ('read_file', 'zh', '读取文件', '读取工作区文件，返回内容和文件元数据。'),
    ('read_file', 'en', 'Read File', 'Read a workspace file and return its content with file metadata.'),
    ('search_memory', 'zh', '搜索记忆', '在记忆中搜索来自之前交互的相关信息。'),
    ('search_memory', 'en', 'Search Memory', 'Search memory for relevant information from previous interactions.'),
    ('send_email', 'zh', '发送邮件', '向指定收件人发送 HTML 格式邮件，支持抄送和密送。'),
    ('send_email', 'en', 'Send Email', 'Send HTML email to specified recipients, with CC and BCC support.'),
    ('store_memory', 'zh', '保存记忆', '将重要信息保存为短期记忆素材，以便未来回忆。'),
    ('store_memory', 'en', 'Store Memory', 'Save important information as short-term memory for future recall.'),
    ('tavily_search', 'zh', 'Tavily 网页搜索', '使用 Tavily 进行互联网搜索，返回与你的查询最相关的结果。'),
    ('tavily_search', 'en', 'Tavily Web Search', 'Search the internet with Tavily and return the most relevant results for your query.'),
    ('terminal', 'zh', '终端', '通过 SSH 在远程终端上执行 shell 命令，支持会话管理。'),
    ('terminal', 'en', 'Terminal', 'Execute shell commands on a remote terminal over SSH with session support.'),
    ('upload_to_s3', 'zh', '上传到 S3', '将本轮工作区文件上传到 S3/MinIO，返回永久 S3 对象地址。'),
    ('upload_to_s3', 'en', 'Upload to S3', 'Upload a workspace file to S3/MinIO and return a permanent S3 URL.')
) AS v(tool_name, locale, display_name, display_description)
WHERE NOT EXISTS (
    SELECT 1
    FROM nexent.ag_tool_display_text_t AS t
    WHERE t.tool_name = v.tool_name
      AND t.locale = v.locale
      AND t.delete_flag = 'N'
);

-- Source migration: v2.10_022_tool_description_i18n.sql
-- Source SHA-256: eb70075a929f35dbcb6335fd35fc16d39b2eea598ee7645ca8427000040f8c52

-- Tool descriptions are model-facing prompt text. Keep the original
-- description column untouched, add locale-specific columns, seed built-in
-- local tools from the SDK catalog, and remove the retired display-text table.
ALTER TABLE nexent.ag_tool_info_t
    ADD COLUMN IF NOT EXISTS description_zh VARCHAR,
    ADD COLUMN IF NOT EXISTS description_en VARCHAR;

COMMENT ON COLUMN nexent.ag_tool_info_t.description_zh IS 'Chinese tool description used in model prompts';
COMMENT ON COLUMN nexent.ag_tool_info_t.description_en IS 'English tool description used in model prompts';

WITH seed(name, class_name, description_en, description_zh, output_type, category, labels, is_user_selectable) AS (
    VALUES
    ('aidp_search', 'AidpSearchTool', 'Searches AIDP knowledge bases using configured vector, full-text, graph or combined retrieval. Returns text, table, and image chunks with title and text content. Image chunks include a safe Markdown image marker. When an image is relevant, copy that marker unchanged into the answer near the paragraph it illustrates; never invent or expose an image URL. Use when users ask about domain-specific knowledge stored in AIDP knowledge bases.', '按已配置的向量、全文、图谱或组合方式检索 AIDP 知识库，返回可引用的文本、表格和图片结果。', 'string', 'search', NULL, FALSE),
    ('analyze_audio', 'AnalyzeAudioTool', 'This tool uses the configured video understanding model to understand audio based on your query and then returns an audio analysis result.
It is used to understand and analyze one audio file, with sources supporting S3 URLs (s3://bucket/key or /bucket/key), HTTP, and HTTPS URLs.
Use this tool when you want to retrieve information contained in audio and provide the audio URL and your query.', '使用视频理解模型，根据你的问题理解音频，并返回音频分析结果。可用于理解和分析一个音频文件，支持 S3 URL（s3://bucket/key 或 /bucket/key）、HTTP 和 HTTPS URL。', 'string', 'multimodal', NULL, TRUE),
    ('analyze_image', 'AnalyzeImageTool', 'This tool uses the configured image understanding model to understand images based on your query and then returns a description of the image.
It is used to understand and analyze multiple images, with image sources supporting S3 URLs (s3://bucket/key or /bucket/key), HTTP, and HTTPS URLs.
Use this tool when you want to retrieve information contained in an image and provide the image''s URL and your query.', '使用图片理解模型，根据你的提示词来理解图像，并返回图像的描述。可用于理解和分析多张图片，支持 S3 URLs（s3://bucket/key 或 /bucket/key）、HTTP 和 HTTPS URL。', 'array', 'multimodal', NULL, TRUE),
    ('analyze_text_file', 'AnalyzeTextFileTool', 'Extract content from text files and analyze them using a large language model based on your query. Supports multiple files from S3 URLs (s3://bucket/key or /bucket/key), HTTP, and HTTPS URLs. The tool will extract text content from each file and return an analysis based on your question.', '从文本文件中提取内容，并根据你的问题使用大语言模型进行分析。支持来自 S3、HTTP 和 HTTPS URL 的多个文件。支持 s3://bucket/key、/bucket/key、http:// 和 https:// URL。该工具将从每个文件中提取文本内容，并根据你的问题返回分析结果。', 'array', 'multimodal', NULL, TRUE),
    ('analyze_video', 'AnalyzeVideoTool', 'This tool uses the configured video understanding model to understand video based on your query and then returns a video analysis result.
It is used to understand and analyze one video, with sources supporting S3 URLs (s3://bucket/key or /bucket/key), HTTP, and HTTPS URLs.
Use this tool when you want to retrieve information contained in a video and provide the video URL and your query.', '使用视频理解模型，根据你的问题理解视频，并返回视频分析结果。可用于理解和分析一个视频，支持 S3 URL（s3://bucket/key 或 /bucket/key）、HTTP 和 HTTPS URL。', 'string', 'multimodal', NULL, TRUE),
    ('create_directory', 'CreateDirectoryTool', 'Create a workspace directory; an existing directory is left unchanged.', '在工作区创建目录；目标目录已存在时保持原状。', 'string', 'file', NULL, TRUE),
    ('create_file', 'CreateFileTool', 'Create a workspace file and write content to it. Missing parent directories are created.', '在工作区创建文件并写入内容；父目录不存在时自动创建。', 'string', 'file', NULL, TRUE),
    ('datamate_search', 'DataMateSearchTool', 'Performs a DataMate knowledge base search based on your query then returns the top search results. A tool for retrieving domain-specific knowledge, documents, and information stored in the DataMate knowledge base. Use this tool when users ask questions related to specialized knowledge, technical documentation, domain expertise, or any information that has been indexed in the DataMate knowledge base. Suitable for queries requiring access to stored knowledge that may not be publicly available.', '基于你的查询词在 DataMate 知识库中进行搜索，返回最相关的搜索结果。适用于检索 DataMate 知识库中存储的领域专业知识、文档和信息。当用户询问与专业知识、技术文档、领域专长或任何已在 DataMate 知识库中建立索引的信息相关的问题时，请使用此工具。', 'string', 'search', NULL, TRUE),
    ('deepseek_search', 'DeepSeekSearchTool', 'Search public webpages using DeepSeek for current information and return citable sources.', '使用 DeepSeek 检索公开网页，获取实时信息并返回可引用的来源。', 'string', 'search', '["search"]'::jsonb, TRUE),
    ('delete_directory', 'DeleteDirectoryTool', 'Permanently delete a workspace directory and all its contents.', '永久删除工作区目录及其全部内容，此操作不可恢复。', 'string', 'file', NULL, TRUE),
    ('delete_file', 'DeleteFileTool', 'Delete one workspace file. This action is irreversible and does not delete directories.', '删除单个工作区文件。此操作不可恢复，也不会删除目录。', 'string', 'file', NULL, TRUE),
    ('dify_search', 'DifySearchTool', 'Performs a search on a Dify knowledge base based on your query then returns the top search results. A tool for retrieving domain-specific knowledge, documents, and information stored in Dify knowledge bases. Use this tool when users ask questions related to specialized knowledge, technical documentation, domain expertise, or any information that has been indexed in Dify knowledge bases. Suitable for queries requiring access to stored knowledge that may not be publicly available.', '基于你的查询词在 Dify 知识库中进行搜索，返回最相关的搜索结果。适用于检索 Dify 知识库中存储的领域专业知识、文档和信息。当用户询问与专业知识、技术文档、领域专长或任何已在 Dify 知识库中建立索引的信息相关的问题时，请使用此工具。', 'string', 'search', NULL, TRUE),
    ('download_from_s3', 'DownloadFromS3Tool', 'Download an authorized S3/MinIO object into the run workspace. Returns a local path for subsequent file tools.', '将已授权的 S3/MinIO 对象下载到本轮隔离工作区，返回供文件工具使用的本地路径。', 'string', 'file', NULL, FALSE),
    ('exa_search', 'ExaSearchTool', 'Performs a internet search based on your query (think a Google search) then returns the top search results. A tool for retrieving publicly available information, news, general knowledge, or non-proprietary data from the internet. Use this for real-time open-domain updates, broad topics, or or general knowledge queries', '基于你的查询词进行互联网搜索，返回最相关的搜索结果。适用于获取公开信息、新闻、通用知识或互联网上的非专有数据。特别适合实时信息更新、广泛话题或通用知识查询。', 'string', 'search', NULL, TRUE),
    ('get_email', 'GetEmailTool', 'Get emails from email server. Supports filtering emails by time range and sender (sender must be an email address, not a name or non-ASCII string; subject filtering is not supported due to IMAP limitations).', '获取邮件，支持按时间范围和发件人筛选。受 IMAP 限制，暂不支持按主题筛选。', 'string', 'email', NULL, TRUE),
    ('haotian_search', 'HaotianSearchTool', 'Performs a search on Haotian external knowledge bases based on your query then returns the top search results.', '基于你的查询词在 Haotian 外部知识库中进行检索，返回最相关的搜索结果。', 'string', 'search', NULL, TRUE),
    ('idata_search', 'IdataSearchTool', 'Performs a search on an iData knowledge base based on your query then returns the top search results. A tool for retrieving domain-specific knowledge, documents, and information stored in iData knowledge bases. Use this tool when users ask questions related to specialized knowledge, technical documentation, domain expertise, or any information that has been indexed in iData knowledge bases. Suitable for queries requiring access to stored knowledge that may not be publicly available.', '基于你的查询词在 iData 知识库中进行搜索，返回最相关的搜索结果。适用于检索 iData 知识库中存储的领域专业知识、文档和信息。当用户询问与专业知识、技术文档、领域专长或任何已在 iData 知识库中建立索引的信息相关的问题时，请使用此工具。特别适合需要访问可能无法公开获取的存储知识的查询。', 'string', 'search', NULL, TRUE),
    ('ind_aidp_search', 'IndependentAidpSearchTool', 'Searches independently configured AIDP knowledge bases using configured vector, full-text, graph or combined retrieval. The configured knowledge bases are the default scope; callers may provide a different kds_list for one invocation. Image results include safe image markers; copy a relevant marker unchanged into the final answer and never invent or expose an AIDP image URL.', '按已配置的向量、全文、图谱或组合方式检索独立 AIDP 知识库。工具配置提供默认知识库范围，每次调用也可以传入不同的 kds_list。相关图片需原样引用结果中的安全图片标记。', 'string', 'search', NULL, TRUE),
    ('linkup_search', 'LinkupSearchTool', 'Performs a search using the Linkup API and returns the top search results. A tool for retrieving publicly available information, news, general knowledge, or non-proprietary data from the internet. Use this for real-time open-domain updates, broad topics, or general knowledge queries.', '使用 Linkup API 进行搜索，返回最相关的搜索结果。适用于获取公开信息、新闻、通用知识或互联网上的非专有数据。特别适合实时信息更新、广泛话题或通用知识查询。', 'string', 'search', NULL, TRUE),
    ('list_directory', 'ListDirectoryTool', 'List workspace directory contents as a tree with file metadata.', '以树形结构列出工作区目录内容及文件元数据。', 'string', 'file', NULL, TRUE),
    ('move_item', 'MoveItemTool', 'Move a workspace file or directory. Missing destination parents are created; existing targets are never overwritten.', '移动工作区文件或目录；目标父目录不存在时自动创建，目标已存在时不会覆盖。', 'string', 'file', NULL, TRUE),
    ('mssql_database', 'MsSqlTool', 'Execute SQL queries on Microsoft SQL Server database. This tool provides a standardized interface for AI agents to query SQL Server databases. It supports parameter binding and security controls. Security restrictions: DROP DATABASE, GRANT, REVOKE, CREATE USER, INTO OUTFILE, LOAD DATA INFILE, and EXEC xp_* are forbidden. UPDATE and DELETE statements require a WHERE clause. Input: sql, parameters (optional). Output: JSON containing execution status, column names, rows, row_count, and execution_time_ms.', '在 Microsoft SQL Server 数据库上执行 SQL 查询。该工具为 AI 智能体提供标准化的 SQL Server 数据库操作接口。支持参数绑定和安全控制。安全限制：禁止执行 DROP DATABASE、GRANT、REVOKE、CREATE USER、INTO OUTFILE、LOAD DATA INFILE、EXEC xp_* 等危险操作。UPDATE 和 DELETE 语句必须包含 WHERE 子句。输入：sql、parameters（可选）。输出：JSON格式的执行状态、列名、行数据、行数、执行时间。', 'string', 'database', NULL, TRUE),
    ('mysql_database', 'MySqlTool', 'Execute SQL queries on MySQL database. This tool provides a standardized interface for AI agents to query MySQL databases. It supports parameter binding and security controls. Security restrictions: DROP DATABASE, GRANT, REVOKE, CREATE USER, INTO OUTFILE, LOAD DATA INFILE are forbidden. UPDATE and DELETE statements require a WHERE clause. Input: sql, parameters (optional). Output: JSON containing execution status, column names, rows, row_count, and execution_time_ms.', '在 MySQL 数据库上执行 SQL 查询。该工具为 AI 智能体提供标准化的 MySQL 数据库操作接口。支持参数绑定和安全控制。安全限制：禁止执行 DROP DATABASE、GRANT、REVOKE、CREATE USER、INTO OUTFILE、LOAD DATA INFILE 等危险操作。UPDATE 和 DELETE 语句必须包含 WHERE 子句。输入：sql、parameters（可选）。输出：JSON格式的执行状态、列名、行数据、行数、执行时间。', 'string', 'database', NULL, TRUE),
    ('parallel_executor', 'ParallelExecutorTool', 'Run independent available tools or sub-agents in parallel. Dependent calls must run sequentially.', '并行执行多个互不依赖的可用工具或子智能体调用。有依赖的调用须串行执行。', 'any', NULL, NULL, TRUE),
    ('postgres_database', 'PostgreSqlTool', 'Execute SQL queries on PostgreSQL database. This tool provides a standardized interface for AI agents to query PostgreSQL databases. It supports parameter binding and security controls. Security restrictions: DROP DATABASE, GRANT, REVOKE, CREATE USER, INTO OUTFILE, LOAD DATA INFILE are forbidden. UPDATE and DELETE statements require a WHERE clause. Input: sql, parameters (optional). Output: JSON containing execution status, column names, rows, row_count, and execution_time_ms.', '在 PostgreSQL 数据库上执行 SQL 查询。该工具为 AI 智能体提供标准化的 PostgreSQL 数据库操作接口。支持参数绑定和安全控制。安全限制：禁止执行 DROP DATABASE、GRANT、REVOKE、CREATE USER、INTO OUTFILE、LOAD DATA INFILE 等危险操作。UPDATE 和 DELETE 语句必须包含 WHERE 子句。输入：sql、parameters（可选）。输出：JSON格式的执行状态、列名、行数据、行数、执行时间。', 'string', 'database', NULL, TRUE),
    ('ragflow_search', 'RAGFlowSearchTool', 'Performs a search on a RAGFlow knowledge base based on your query then returns the top search results. A tool for retrieving domain-specific knowledge, documents, and information stored in RAGFlow knowledge bases. Use this tool when users ask questions related to specialized knowledge, technical documentation, domain expertise, or any information that has been indexed in RAGFlow datasets. Suitable for queries requiring access to stored knowledge that may not be publicly available.', '基于你的查询词在 RAGFlow 知识库中进行搜索，返回最相关的搜索结果。适用于检索 RAGFlow 知识库中存储的领域专业知识、文档和信息。当用户询问与专业知识、技术文档、领域专长或任何已在 RAGFlow 知识库中建立索引的信息相关的问题时，请使用此工具。', 'string', 'search', NULL, TRUE),
    ('read_file', 'ReadFileTool', 'Read a workspace file and return its content with file metadata.', '读取工作区文件，返回内容和文件元数据。', 'string', 'file', NULL, TRUE),
    ('search_memory', 'SearchMemoryTool', 'Search memory for relevant information from previous interactions. Use this when you need context about the user''s preferences, past decisions, or previously discussed topics that aren''t in the current conversation. The system already provides some memory context automatically -- use this tool when you need to search for specific information not already available.', '在记忆中搜索来自之前交互的相关信息。当你需要了解用户的偏好、过去的决策或当前对话中未提及的之前讨论过的话题时使用此工具。系统已自动提供一些记忆上下文 -- 仅在需要搜索尚未提供的特定信息时使用此工具。', 'string', 'search', NULL, TRUE),
    ('send_email', 'SendEmailTool', 'Send email to specified recipients. Supports only HTML formatted email content, and can add multiple recipients, CC, and BCC.', '发送邮件：向指定收件人发送 HTML 格式邮件，支持添加多个收件人、抄送和密送。', 'string', 'email', NULL, TRUE),
    ('store_memory', 'StoreMemoryTool', 'Save important information as short-term memory evidence for future recall and autonomous Dreaming consolidation. Use this when the user shares personal preferences, facts about themselves, project context, or instructions that should persist across the current conversation. Do NOT store transient information like temporary calculations, information already in the knowledge base, or data the user explicitly says to forget.', '将重要信息保存为短期记忆素材，以便未来回忆并由 Dreaming 自主整合。当用户分享个人偏好、关于自己的事实、项目上下文或应在本对话中保留的指令时使用此工具。不要存储临时信息，如临时计算结果、知识库中已有的信息或用户明确要求遗忘的数据。', 'string', 'database', NULL, TRUE),
    ('tavily_search', 'TavilySearchTool', 'Performs a internet search based on your query (think a Google search) then returns the top search results. A tool for retrieving publicly available information, news, general knowledge, or non-proprietary data from the internet. Use this for real-time open-domain updates, broad topics, or or general knowledge queries', '基于你的查询词进行互联网搜索，返回最相关的搜索结果。适用于获取公开信息、新闻、通用知识或互联网上的非专有数据。特别适合实时信息更新、广泛话题或通用知识查询。', 'string', 'search', NULL, TRUE),
    ('terminal', 'TerminalTool', 'Execute shell commands on a remote terminal via SSH connection. Supports session management to maintain shell state across commands. Uses password authentication for secure connection. Returns the command output as a string.', '通过 SSH 连接在远程终端上执行 shell 命令。支持会话管理以在多个命令之间保持 shell 状态。使用密码认证确保连接安全。返回命令执行的输出结果。', 'string', 'terminal', NULL, TRUE),
    ('upload_to_s3', 'UploadToS3Tool', 'Upload a file from this run''s workspace to S3/MinIO. Returns a permanent S3 URL. Use that URL in user-facing Markdown links and images; never create or expose a presigned URL in the final answer.', '将本轮工作区文件上传到 S3/MinIO，返回永久 S3 对象地址；最终回答中的文件链接和图片必须使用该 S3 地址，不要创建或暴露预签名链接。', 'string', 'file', NULL, FALSE),
    ('knowledge_base_search', 'KnowledgeBaseSearchTool', 'Performs a local knowledge base search based on your query then returns the top search results. A tool for retrieving domain-specific knowledge, documents, and information stored in the local knowledge base. Use this tool when users ask questions related to specialized knowledge, technical documentation, domain expertise, personal notes, or any information that has been indexed in the knowledge base. Suitable for queries requiring access to stored knowledge that may not be publicly available.', '执行本地知识库检索并返回最相关的结果。', 'string', 'search', NULL, FALSE)
),
updated AS (
    UPDATE nexent.ag_tool_info_t AS t
    SET description_en = CASE
            WHEN NULLIF(btrim(t.description_en), '') IS NULL THEN s.description_en
            ELSE t.description_en
        END,
        description_zh = CASE
            WHEN NULLIF(btrim(t.description_zh), '') IS NULL THEN s.description_zh
            ELSE t.description_zh
        END
    FROM seed AS s
    WHERE t.source = 'local'
      AND t.delete_flag = 'N'
      AND t.name = s.name
      AND (
          (NULLIF(btrim(t.description_en), '') IS NULL AND s.description_en IS NOT NULL)
          OR (NULLIF(btrim(t.description_zh), '') IS NULL AND s.description_zh IS NOT NULL)
      )
    RETURNING 1
)
INSERT INTO nexent.ag_tool_info_t (
    name, class_name, description_zh, description_en, source, author, usage,
    params, inputs, output_type, category, labels, is_user_selectable,
    is_available, origin_name, created_by, updated_by, delete_flag
)
SELECT
    s.name, s.class_name, s.description_zh, s.description_en, 'local',
    'asset_owner_tenant_id', NULL, '[]'::json, '{}', s.output_type,
    s.category, COALESCE(s.labels, '[]'::jsonb), s.is_user_selectable,
    TRUE, s.name, 'system', 'system', 'N'
FROM seed AS s
WHERE NOT EXISTS (
    SELECT 1
    FROM nexent.ag_tool_info_t AS t
    WHERE t.author = 'asset_owner_tenant_id'
      AND t.source = 'local'
      AND t.delete_flag = 'N'
      AND t.name = s.name
);

DROP TABLE IF EXISTS nexent.ag_tool_display_text_t;
