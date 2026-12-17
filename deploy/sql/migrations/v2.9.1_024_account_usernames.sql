-- Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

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
