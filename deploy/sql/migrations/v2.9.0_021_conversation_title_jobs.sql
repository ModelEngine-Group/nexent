-- Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

CREATE TABLE IF NOT EXISTS nexent.conversation_title_job_t (
    conversation_id integer PRIMARY KEY,
    first_message_id integer NOT NULL,
    user_id varchar(100) NOT NULL,
    tenant_id varchar(100) NOT NULL,
    language varchar(2) NOT NULL,
    available_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP,
    attempts integer NOT NULL DEFAULT 0,
    lease_token varchar(32)
);

CREATE INDEX IF NOT EXISTS conversation_title_job_available_idx
    ON nexent.conversation_title_job_t (available_at, conversation_id);

COMMENT ON TABLE nexent.conversation_title_job_t IS 'Pending automatic titles for accepted first messages.';
COMMENT ON COLUMN nexent.conversation_title_job_t.conversation_id IS 'Conversation being named and unique job key.';
COMMENT ON COLUMN nexent.conversation_title_job_t.first_message_id IS 'Persisted first user message used to generate the title.';
COMMENT ON COLUMN nexent.conversation_title_job_t.user_id IS 'Conversation owner who submitted the first message.';
COMMENT ON COLUMN nexent.conversation_title_job_t.tenant_id IS 'Tenant owning the conversation and title model.';
COMMENT ON COLUMN nexent.conversation_title_job_t.language IS 'Language of the original submission.';
COMMENT ON COLUMN nexent.conversation_title_job_t.available_at IS 'UTC eligibility time, or lease expiry while claimed.';
COMMENT ON COLUMN nexent.conversation_title_job_t.attempts IS 'Number of model attempts claimed.';
COMMENT ON COLUMN nexent.conversation_title_job_t.lease_token IS 'Unique token fencing completion and retries.';
