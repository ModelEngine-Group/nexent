-- Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
-- Require an explicit end marker even if the copy client accepted a short stream.
DO $snapshot$
BEGIN
    IF (SELECT count(*) FROM pg_temp.account_snapshot WHERE data='{"complete":true}') <> 1 THEN
        RAISE EXCEPTION 'Incomplete Supabase account snapshot';
    END IF;
END
$snapshot$;

SET LOCAL TIME ZONE 'UTC';
CREATE TEMP TABLE account_source ON COMMIT DROP AS
WITH mapped AS (
    SELECT (data->>'id')::uuid::text AS user_id,
           lower(regexp_replace(data->>'email', '^\s+|\s+$', '', 'g')) AS user_email,
           nullif(data->>'encrypted_password','') AS password_hash,
           (data->>'email_confirmed_at')::timestamptz AT TIME ZONE 'UTC' AS email_confirmed_at,
           coalesce((data->>'created_at')::timestamptz, now()) AT TIME ZONE 'UTC' AS create_time,
           coalesce((data->>'updated_at')::timestamptz, now()) AT TIME ZONE 'UTC' AS update_time,
           CASE WHEN nullif(data->>'deleted_at','') IS NOT NULL
                     OR (data->>'banned_until')::timestamptz > now()
                     OR (data->>'is_anonymous')::boolean
                THEN 'Y' ELSE 'N' END AS delete_flag,
           jsonb_build_object(
               'raw_user_meta_data', coalesce(nullif(data->'raw_user_meta_data','null'), '{}'),
               'raw_app_meta_data', coalesce(nullif(data->'raw_app_meta_data','null'), '{}'),
               'source_provider_identities', coalesce(nullif(data->'source_provider_identities','null'), '[]'),
               'phone', data->'phone', 'phone_confirmed_at', data->'phone_confirmed_at',
               'last_sign_in_at', data->'last_sign_in_at', 'invited_at', data->'invited_at',
               'banned_until', data->'banned_until', 'source_deleted_at', data->'deleted_at'
           ) AS source_metadata
    FROM pg_temp.account_snapshot WHERE data <> '{"complete":true}'
)
SELECT mapped.*, count(*) OVER (PARTITION BY user_id) AS copies,
       password_hash IS NOT NULL AS password_login_enabled, 0 AS token_version,
       CASE WHEN password_hash ~ '^\$2[aby]\$(0[4-9]|1[0-6])\$[./A-Za-z0-9]{53}$' THEN 'bcrypt'
            WHEN password_hash ~ '^scrypt\$16384\$8\$1\$[A-Za-z0-9+/]{22}==\$[A-Za-z0-9+/]{43}=$' THEN 'scrypt'
       END AS password_hash_scheme
FROM mapped;

DO $validate$
DECLARE account record;
BEGIN
    IF EXISTS (SELECT 1 FROM pg_temp.account_source
               WHERE user_id IS NULL OR user_email IS NULL OR length(user_email)>255
                  OR position('@' IN user_email)=0) THEN
        RAISE EXCEPTION 'Unsupported Supabase identity';
    END IF;
    IF EXISTS (SELECT 1 FROM pg_temp.account_source WHERE password_login_enabled AND password_hash_scheme IS NULL) THEN
        RAISE EXCEPTION 'Unsupported Supabase password format';
    END IF;
    IF EXISTS (SELECT 1 FROM pg_temp.account_source WHERE octet_length(source_metadata::text)>1048576) THEN
        RAISE EXCEPTION 'Supabase account metadata exceeds the import limit';
    END IF;
    FOR account IN
        SELECT DISTINCT user_id, user_email FROM pg_temp.account_source WHERE copies>1 ORDER BY user_id, user_email
    LOOP
        RAISE WARNING '[account-migration][warning] Duplicate source user ID %', row_to_json(account);
    END LOOP;
END
$validate$;
