-- Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

BEGIN;

CREATE TABLE IF NOT EXISTS nexent.evolution_task_t (
    task_id SERIAL PRIMARY KEY,
    tenant_id VARCHAR(100) NOT NULL,
    title VARCHAR(100) NOT NULL,
    kind VARCHAR(30) NOT NULL,
    trigger VARCHAR(30),
    status VARCHAR(30) NOT NULL,
    source_evaluation_id BIGINT,
    agent_id INTEGER,
    base_version INTEGER,
    conversation_id INTEGER,
    assistant_message_id INTEGER,
    source_run_id VARCHAR(32),
    source_epoch INTEGER,
    selected_candidate_id INTEGER,
    objective TEXT,
    max_rounds INTEGER NOT NULL,
    batch_size INTEGER NOT NULL,
    max_agent_runs INTEGER,
    consumed_runs INTEGER DEFAULT 0 NOT NULL,
    stop_reason VARCHAR(64),
    snapshot JSONB NOT NULL,
    suggestion JSONB,
    created_by VARCHAR(100),
    create_time TIMESTAMP DEFAULT CURRENT_TIMESTAMP NOT NULL,
    updated_by VARCHAR(100),
    update_time TIMESTAMP DEFAULT CURRENT_TIMESTAMP NOT NULL,
    delete_flag VARCHAR(1) DEFAULT 'N' NOT NULL
);
COMMENT ON COLUMN nexent.evolution_task_t.task_id IS 'Stable task identifier';
COMMENT ON COLUMN nexent.evolution_task_t.tenant_id IS 'Tenant that owns this record';
COMMENT ON COLUMN nexent.evolution_task_t.title IS 'Short title for the task center';
COMMENT ON COLUMN nexent.evolution_task_t.kind IS 'Offline experiment or online suggestion';
COMMENT ON COLUMN nexent.evolution_task_t.trigger IS 'How an online reply was selected';
COMMENT ON COLUMN nexent.evolution_task_t.status IS 'Current computation state';
COMMENT ON COLUMN nexent.evolution_task_t.source_evaluation_id IS 'Original report that supplied the form';
COMMENT ON COLUMN nexent.evolution_task_t.agent_id IS 'Root agent identity';
COMMENT ON COLUMN nexent.evolution_task_t.base_version IS 'Frozen published version';
COMMENT ON COLUMN nexent.evolution_task_t.conversation_id IS 'Private online conversation';
COMMENT ON COLUMN nexent.evolution_task_t.assistant_message_id IS 'Root assistant reply';
COMMENT ON COLUMN nexent.evolution_task_t.source_run_id IS 'Admitted run associated with the reply';
COMMENT ON COLUMN nexent.evolution_task_t.source_epoch IS 'Conversation opt-in period at admission';
COMMENT ON COLUMN nexent.evolution_task_t.selected_candidate_id IS 'Last candidate accepted by full validation';
COMMENT ON COLUMN nexent.evolution_task_t.objective IS 'Optional improvement goal';
COMMENT ON COLUMN nexent.evolution_task_t.max_rounds IS 'Maximum generation rounds';
COMMENT ON COLUMN nexent.evolution_task_t.batch_size IS 'Maximum issues selected per round';
COMMENT ON COLUMN nexent.evolution_task_t.max_agent_runs IS 'Execution budget including multi-turn prefixes';
COMMENT ON COLUMN nexent.evolution_task_t.consumed_runs IS 'Number of agent calls already consumed';
COMMENT ON COLUMN nexent.evolution_task_t.stop_reason IS 'Machine-readable termination reason';
COMMENT ON COLUMN nexent.evolution_task_t.snapshot IS 'Frozen settings and references to private material';
COMMENT ON COLUMN nexent.evolution_task_t.suggestion IS 'Online diagnosis and source revision';
COMMENT ON COLUMN nexent.evolution_task_t.created_by IS 'User that created the record';
COMMENT ON COLUMN nexent.evolution_task_t.create_time IS 'Time the record was created';
COMMENT ON COLUMN nexent.evolution_task_t.updated_by IS 'Last modifying user';
COMMENT ON COLUMN nexent.evolution_task_t.update_time IS 'Last modification time';
COMMENT ON COLUMN nexent.evolution_task_t.delete_flag IS 'Active records have marker N';
CREATE INDEX IF NOT EXISTS ix_evo_task_created_by_create_time ON nexent.evolution_task_t (tenant_id, created_by, create_time);
CREATE INDEX IF NOT EXISTS ix_evo_task_conversation_id_assistant_message_id ON nexent.evolution_task_t (tenant_id, conversation_id, assistant_message_id);

CREATE TABLE IF NOT EXISTS nexent.evolution_attempt_t (
    attempt_id SERIAL PRIMARY KEY,
    tenant_id VARCHAR(100) NOT NULL,
    task_id INTEGER NOT NULL,
    attempt_no INTEGER NOT NULL,
    parent_id INTEGER,
    phase VARCHAR(30) NOT NULL,
    result VARCHAR(30),
    issue_ref TEXT,
    target_ids JSONB NOT NULL,
    report_refs JSONB NOT NULL,
    decision JSONB,
    run_count INTEGER DEFAULT 0 NOT NULL,
    start_time TIMESTAMP,
    end_time TIMESTAMP,
    created_by VARCHAR(100),
    create_time TIMESTAMP DEFAULT CURRENT_TIMESTAMP NOT NULL,
    updated_by VARCHAR(100),
    update_time TIMESTAMP DEFAULT CURRENT_TIMESTAMP NOT NULL,
    delete_flag VARCHAR(1) DEFAULT 'N' NOT NULL
);
COMMENT ON COLUMN nexent.evolution_attempt_t.attempt_id IS 'Stable attempt identifier';
COMMENT ON COLUMN nexent.evolution_attempt_t.tenant_id IS 'Tenant that owns this record';
COMMENT ON COLUMN nexent.evolution_attempt_t.task_id IS 'Owning task';
COMMENT ON COLUMN nexent.evolution_attempt_t.attempt_no IS 'Task-local order starting at zero for the baseline';
COMMENT ON COLUMN nexent.evolution_attempt_t.parent_id IS 'Actual parent candidate used for this attempt';
COMMENT ON COLUMN nexent.evolution_attempt_t.phase IS 'Current or last execution phase';
COMMENT ON COLUMN nexent.evolution_attempt_t.result IS 'Final comparison outcome';
COMMENT ON COLUMN nexent.evolution_attempt_t.issue_ref IS 'Object key for the diagnosis';
COMMENT ON COLUMN nexent.evolution_attempt_t.target_ids IS 'Scored target case identifiers';
COMMENT ON COLUMN nexent.evolution_attempt_t.report_refs IS 'Report references by execution phase';
COMMENT ON COLUMN nexent.evolution_attempt_t.decision IS 'Diagnosis, chosen edit and comparison evidence';
COMMENT ON COLUMN nexent.evolution_attempt_t.run_count IS 'Agent runs consumed in this attempt';
COMMENT ON COLUMN nexent.evolution_attempt_t.start_time IS 'Beginning of this attempt';
COMMENT ON COLUMN nexent.evolution_attempt_t.end_time IS 'Completion time';
COMMENT ON COLUMN nexent.evolution_attempt_t.created_by IS 'User that created the record';
COMMENT ON COLUMN nexent.evolution_attempt_t.create_time IS 'Time the record was created';
COMMENT ON COLUMN nexent.evolution_attempt_t.updated_by IS 'Last modifying user';
COMMENT ON COLUMN nexent.evolution_attempt_t.update_time IS 'Last modification time';
COMMENT ON COLUMN nexent.evolution_attempt_t.delete_flag IS 'Active records have marker N';
CREATE INDEX IF NOT EXISTS ix_evo_attempt_attempt_no ON nexent.evolution_attempt_t (task_id, attempt_no);

CREATE TABLE IF NOT EXISTS nexent.evolution_candidate_t (
    candidate_id SERIAL PRIMARY KEY,
    tenant_id VARCHAR(100) NOT NULL,
    attempt_id INTEGER NOT NULL,
    content_digest VARCHAR(71) NOT NULL,
    status VARCHAR(30) NOT NULL,
    approved_by VARCHAR(100),
    approved_at TIMESTAMP,
    published_version INTEGER,
    delta_ref TEXT NOT NULL,
    cumulative_diff_ref TEXT NOT NULL,
    validation JSONB,
    approved_target JSONB,
    release JSONB,
    release_note TEXT,
    created_by VARCHAR(100),
    create_time TIMESTAMP DEFAULT CURRENT_TIMESTAMP NOT NULL,
    updated_by VARCHAR(100),
    update_time TIMESTAMP DEFAULT CURRENT_TIMESTAMP NOT NULL,
    delete_flag VARCHAR(1) DEFAULT 'N' NOT NULL
);
COMMENT ON COLUMN nexent.evolution_candidate_t.candidate_id IS 'Stable candidate identifier';
COMMENT ON COLUMN nexent.evolution_candidate_t.tenant_id IS 'Tenant that owns this record';
COMMENT ON COLUMN nexent.evolution_candidate_t.attempt_id IS 'Attempt that produced this candidate';
COMMENT ON COLUMN nexent.evolution_candidate_t.content_digest IS 'Digest of the full change set';
COMMENT ON COLUMN nexent.evolution_candidate_t.status IS 'Review and release state';
COMMENT ON COLUMN nexent.evolution_candidate_t.approved_by IS 'Approving user identifier';
COMMENT ON COLUMN nexent.evolution_candidate_t.approved_at IS 'Time of approval';
COMMENT ON COLUMN nexent.evolution_candidate_t.published_version IS 'Published agent version';
COMMENT ON COLUMN nexent.evolution_candidate_t.delta_ref IS 'Storage key of the edit relative to the parent';
COMMENT ON COLUMN nexent.evolution_candidate_t.cumulative_diff_ref IS 'Storage key of effective changes from baseline';
COMMENT ON COLUMN nexent.evolution_candidate_t.validation IS 'Bound target, phase reports and validation summary';
COMMENT ON COLUMN nexent.evolution_candidate_t.approved_target IS 'Approved resource destination and expected version';
COMMENT ON COLUMN nexent.evolution_candidate_t.release IS 'Actual publication or binding receipt';
COMMENT ON COLUMN nexent.evolution_candidate_t.release_note IS 'Release note or rejection reason';
COMMENT ON COLUMN nexent.evolution_candidate_t.created_by IS 'User that created the record';
COMMENT ON COLUMN nexent.evolution_candidate_t.create_time IS 'Time the record was created';
COMMENT ON COLUMN nexent.evolution_candidate_t.updated_by IS 'Last modifying user';
COMMENT ON COLUMN nexent.evolution_candidate_t.update_time IS 'Last modification time';
COMMENT ON COLUMN nexent.evolution_candidate_t.delete_flag IS 'Active records have marker N';
CREATE INDEX IF NOT EXISTS ix_evo_candidate_attempt_id ON nexent.evolution_candidate_t (attempt_id);

ALTER TABLE nexent.ag_tool_instance_t
    ADD COLUMN IF NOT EXISTS description_override TEXT,
    ADD COLUMN IF NOT EXISTS parameter_description_overrides JSON;
COMMENT ON COLUMN nexent.ag_tool_instance_t.description_override IS 'Version-specific tool description visible to the model';
COMMENT ON COLUMN nexent.ag_tool_instance_t.parameter_description_overrides IS 'Input paths to model-facing descriptions for this binding';

WITH roles AS (
    SELECT DISTINCT user_role, permission_category, permission_type, parent_key
    FROM nexent.role_permission_t
    WHERE permission_category = 'VISIBILITY' AND permission_type = 'LEFT_NAV_MENU'
      AND permission_subtype = '/evaluation'
)
INSERT INTO nexent.role_permission_t
    (role_permission_id, user_role, permission_category, permission_type, permission_subtype, parent_key)
SELECT (SELECT max(role_permission_id) FROM nexent.role_permission_t) + row_number() OVER (ORDER BY user_role),
       user_role, permission_category, permission_type, '/evolution', parent_key
FROM roles r
WHERE NOT EXISTS (
    SELECT 1 FROM nexent.role_permission_t p WHERE p.user_role = r.user_role
      AND p.permission_type = r.permission_type AND p.permission_subtype = '/evolution'
);

COMMIT;
