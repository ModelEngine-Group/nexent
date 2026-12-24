-- Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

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
