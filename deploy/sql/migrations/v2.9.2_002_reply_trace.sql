-- Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

ALTER TABLE nexent.conversation_record_t
    ADD COLUMN IF NOT EXISTS online_evolution_enabled BOOLEAN NOT NULL DEFAULT FALSE,
    ADD COLUMN IF NOT EXISTS online_evolution_epoch INT4 NOT NULL DEFAULT 0;
COMMENT ON COLUMN nexent.conversation_record_t.online_evolution_enabled IS 'Owner opt-in to analyze future business replies in this conversation';
COMMENT ON COLUMN nexent.conversation_record_t.online_evolution_epoch IS 'Consent epoch incremented for each actual change of the online switch';

ALTER TABLE nexent.conversation_run_admission_t
    ADD COLUMN IF NOT EXISTS evolution_enabled_at_admission BOOLEAN NOT NULL DEFAULT FALSE,
    ADD COLUMN IF NOT EXISTS evolution_epoch INT4 NOT NULL DEFAULT 0;
COMMENT ON COLUMN nexent.conversation_run_admission_t.evolution_enabled_at_admission IS 'Snapshot of online analysis consent at original business turn admission';
COMMENT ON COLUMN nexent.conversation_run_admission_t.evolution_epoch IS 'Original conversation consent epoch preserved during recovery';

ALTER TABLE nexent.conversation_message_t
    ADD COLUMN IF NOT EXISTS opinion_comment TEXT,
    ADD COLUMN IF NOT EXISTS feedback_revision INT4 NOT NULL DEFAULT 0,
    ADD COLUMN IF NOT EXISTS reply_revision INT4 NOT NULL DEFAULT 1,
    ADD COLUMN IF NOT EXISTS source_run_id VARCHAR(32),
    ADD COLUMN IF NOT EXISTS source_user_message_id INT4;
COMMENT ON COLUMN nexent.conversation_message_t.opinion_comment IS 'Private optional comment accompanying the current owner rating';
COMMENT ON COLUMN nexent.conversation_message_t.feedback_revision IS 'Revision identifying the feedback reviewed during case import';
COMMENT ON COLUMN nexent.conversation_message_t.reply_revision IS 'Version of the persisted assistant response independent of feedback';
COMMENT ON COLUMN nexent.conversation_message_t.source_run_id IS 'AgentOS root run that produced the reply, absent on legacy and copied messages';
COMMENT ON COLUMN nexent.conversation_message_t.source_user_message_id IS 'User input authorized for the original run including regenerated responses';

ALTER TABLE nexent.trajectory_execution_t
    ADD COLUMN IF NOT EXISTS source_run_id VARCHAR(32);
COMMENT ON COLUMN nexent.trajectory_execution_t.source_run_id IS 'AgentOS logical run shared by archived execution segments for one business reply';

ALTER TABLE nexent.evaluation_set_case_t
    ADD COLUMN IF NOT EXISTS source_ref JSONB;
COMMENT ON COLUMN nexent.evaluation_set_case_t.source_ref IS 'Reviewed trace reference with message and feedback revisions, execution IDs and reviewer';

-- Resolve all segments of one admitted business reply without scanning unrelated conversations.
CREATE INDEX IF NOT EXISTS idx_trajectory_reply_run
    ON nexent.trajectory_execution_t (conversation_id, source_run_id, turn_no)
    WHERE delete_flag = 'N' AND source_run_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_conversation_message_run
    ON nexent.conversation_message_t (conversation_id, source_run_id)
    WHERE delete_flag = 'N' AND source_run_id IS NOT NULL;
