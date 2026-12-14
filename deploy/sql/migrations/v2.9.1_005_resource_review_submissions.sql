-- Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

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

-- Import pending submissions and repair submitters from the early review migration.
DO $review_upgrade$
DECLARE
    imported boolean := false;
    candidate record;
    submitter text;
    problems integer := 0;
BEGIN
    -- Retire legacy pending listings for explicitly deleted versions before checking duplicates.
    FOR candidate IN
        UPDATE nexent.ag_agent_repository_t AS listing
        SET delete_flag = 'Y', updated_by = 'review_migration', update_time = CURRENT_TIMESTAMP
        FROM nexent.ag_tenant_agent_t AS source
        WHERE (source.tenant_id, source.agent_id, source.version_no) =
              (listing.publisher_tenant_id, listing.agent_id, listing.version_no)
          AND source.delete_flag = 'Y'
          AND listing.status = 'pending_review' AND listing.delete_flag <> 'Y'
          AND NOT EXISTS (
              SELECT 1 FROM nexent.ag_resource_review_t AS review
              WHERE review.tenant_id = listing.publisher_tenant_id
                AND review.resource_type = 'agent'
                AND review.repository_id = listing.agent_repository_id
                AND review.delete_flag = 'N'
          )
        RETURNING listing.publisher_tenant_id, listing.agent_repository_id, listing.version_no
    LOOP
        UPDATE nexent.notification_t
        SET is_active = false, updated_by = 'review_migration', update_time = CURRENT_TIMESTAMP
        WHERE tenant_id = candidate.publisher_tenant_id
          AND resource_type = 'agent_repository'
          AND unique_id = candidate.agent_repository_id
          AND event_type = 'repository_review_pending' AND is_active AND delete_flag = 'N';
        RAISE WARNING 'Review upgrade: tenant=%, kind=agent, listing=%, version=%: retired pending listing for deleted source',
            candidate.publisher_tenant_id, candidate.agent_repository_id, candidate.version_no;
    END LOOP;

    IF to_regclass('nexent.schema_migrations') IS NOT NULL THEN
        SELECT EXISTS (
            SELECT 1 FROM nexent.schema_migrations WHERE status IN ('applied','baselined')
            AND migration_id IN ('v2.8.0_004_resource_review_submissions.sql',
                                 'v2.9.0_018_resource_review_submissions.sql',
                                 'v2.9.1_005_resource_review_submissions.sql')
        ) INTO imported;
    END IF;
    IF imported THEN
        -- Only the old branch migration needs correction. Preserve settled decisions.
        IF EXISTS (SELECT 1 FROM nexent.schema_migrations
                   WHERE migration_id IN ('v2.9.0_018_resource_review_submissions.sql',
                                          'v2.9.1_005_resource_review_submissions.sql')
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
            IF submitter <> candidate.submitted_user_id THEN
                UPDATE nexent.ag_resource_review_t SET submitted_user_id=submitter WHERE review_id=candidate.review_id;
            END IF;
        END LOOP;
        IF problems > 0 THEN RAISE EXCEPTION '% unresolved review submissions', problems; END IF;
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
            END IF;
            -- Legacy columns already require Skill metadata and MCP names.
            -- Keep Skill archives as stored; the review service handles unreadable archives.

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
        EXCEPTION WHEN OTHERS THEN
            problems := problems + 1;
            RAISE WARNING 'Review upgrade: tenant=%, kind=%, listing=%: %',
                candidate.tenant,candidate.kind,candidate.listing,SQLERRM;
        END;
    END LOOP;
    IF problems > 0 THEN RAISE EXCEPTION '% invalid review submissions', problems; END IF;
END
$review_upgrade$;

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

COMMIT;
