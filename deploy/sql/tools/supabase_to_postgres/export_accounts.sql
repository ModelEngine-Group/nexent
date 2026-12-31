-- Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY;
SET LOCAL TIME ZONE 'UTC';
SELECT to_regclass('auth.identities') IS NOT NULL AS has_identities \gset
\if :has_identities
  \set providers 'SELECT user_id, jsonb_agg(to_jsonb(i)) AS identities FROM auth.identities i GROUP BY user_id'
\else
  \set providers 'SELECT id AS user_id, NULL::jsonb AS identities FROM auth.users WHERE false'
\endif
-- Only transfer fields consumed by the importer. Never copy recovery tokens.
COPY (
    SELECT jsonb_build_object(
        'id', u.id, 'email', u.email, 'encrypted_password', u.encrypted_password,
        'created_at', u.data->'created_at', 'updated_at', u.data->'updated_at',
        'email_confirmed_at', u.data->'email_confirmed_at',
        'deleted_at', u.data->'deleted_at', 'is_anonymous', u.data->'is_anonymous',
        'banned_until', u.data->'banned_until', 'phone', u.data->'phone',
        'phone_confirmed_at', u.data->'phone_confirmed_at',
        'last_sign_in_at', u.data->'last_sign_in_at', 'invited_at', u.data->'invited_at',
        'raw_user_meta_data', u.data->'raw_user_meta_data',
        'raw_app_meta_data', u.data->'raw_app_meta_data',
        'source_provider_identities', p.identities
    )
    FROM (SELECT id, email, encrypted_password, to_jsonb(a) AS data FROM auth.users a) u
    LEFT JOIN (:providers) p ON p.user_id=u.id
    ORDER BY u.id
) TO STDOUT;
COMMIT;
