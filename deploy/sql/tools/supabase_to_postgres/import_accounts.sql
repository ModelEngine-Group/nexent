-- Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
-- Business roles come only from the original membership and local account tables.
CREATE TABLE IF NOT EXISTS nexent.account_migration_exclusion_t (
    exclusion_id SERIAL PRIMARY KEY,
    user_id VARCHAR(100) NOT NULL UNIQUE,
    exclusion_reason VARCHAR(100) NOT NULL,
    created_by VARCHAR(100) NOT NULL DEFAULT 'auth-migration',
    create_time TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_by VARCHAR(100) NOT NULL DEFAULT 'auth-migration',
    update_time TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    delete_flag VARCHAR(1) NOT NULL DEFAULT 'N'
);
COMMENT ON TABLE nexent.account_migration_exclusion_t IS 'Per-identity evidence for unavailable historical accounts intentionally excluded from local authentication';
COMMENT ON COLUMN nexent.account_migration_exclusion_t.exclusion_id IS 'Technical exclusion evidence identifier';
COMMENT ON COLUMN nexent.account_migration_exclusion_t.user_id IS 'Original historical user identifier';
COMMENT ON COLUMN nexent.account_migration_exclusion_t.exclusion_reason IS 'Source eligibility decision without credential material';
COMMENT ON COLUMN nexent.account_migration_exclusion_t.created_by IS 'Migration actor that recorded the exclusion';
COMMENT ON COLUMN nexent.account_migration_exclusion_t.create_time IS 'UTC exclusion creation time';
COMMENT ON COLUMN nexent.account_migration_exclusion_t.updated_by IS 'Migration actor that last changed the exclusion';
COMMENT ON COLUMN nexent.account_migration_exclusion_t.update_time IS 'UTC exclusion update time';
COMMENT ON COLUMN nexent.account_migration_exclusion_t.delete_flag IS 'N for applicable historical exclusion, Y for retired evidence';

CREATE TEMP TABLE account_import ON COMMIT DROP AS
SELECT s.*, (s.delete_flag='Y') AS source_inactive, coalesce(CASE WHEN p.role_value IS NOT NULL THEN ARRAY[p.role_value]::varchar[] END,a.user_roles) AS role_values,
       coalesce(p.email_value,a.user_email) AS profile_email,
       (p.user_id IS NOT NULL OR a.user_id IS NOT NULL) AS existing,
       NOT EXISTS (SELECT 1 FROM nexent.user_tenant_t u
                   WHERE u.user_id=s.user_id AND u.delete_flag='N') AS orphan
FROM pg_temp.account_source s
LEFT JOIN pg_temp.account_migration_profiles p ON p.user_id=s.user_id
LEFT JOIN nexent.user_account_t a ON a.user_id=s.user_id
WHERE s.copies=1;
UPDATE account_import SET delete_flag='Y' WHERE orphan OR role_values IS NULL OR cardinality(role_values)=0;
CREATE TEMP TABLE account_import_conflicts ON COMMIT DROP AS
SELECT user_id,user_email,profile_email,'Source and historical profile emails differ'::text AS reason
FROM account_import
WHERE delete_flag='N' AND profile_email IS NOT NULL AND lower(trim(profile_email))<>user_email;
INSERT INTO account_import_conflicts (user_id,user_email,reason)
SELECT user_id,email->>'user_email','Conflicting legacy membership email'
FROM pg_temp.legacy_account_emails,LATERAL jsonb_array_elements(emails) AS email;
UPDATE account_import s
SET source_metadata=s.source_metadata || jsonb_build_object('legacy_profile_email',s.profile_email)
WHERE s.delete_flag='N' AND s.profile_email IS NOT NULL AND lower(trim(s.profile_email))<>s.user_email;
UPDATE account_import s
SET source_metadata=s.source_metadata || jsonb_build_object('legacy_membership_emails',e.emails)
FROM pg_temp.legacy_account_emails e WHERE e.user_id=s.user_id;
UPDATE nexent.user_account_t a SET
    user_email=s.user_email,user_roles=s.role_values,password_hash=s.password_hash,password_hash_scheme=s.password_hash_scheme,
    password_login_enabled=s.password_login_enabled,token_version=s.token_version,
    email_confirmed_at=s.email_confirmed_at,source_metadata=s.source_metadata,
    create_time=s.create_time,update_time=s.update_time,delete_flag=s.delete_flag,updated_by='auth-migration'
FROM account_import s WHERE a.user_id=s.user_id;
INSERT INTO nexent.user_account_t
    (user_id,user_email,user_roles,password_hash,password_hash_scheme,password_login_enabled,token_version,
     email_confirmed_at,source_metadata,create_time,update_time,delete_flag,created_by,updated_by)
SELECT user_id,user_email,role_values,password_hash,password_hash_scheme,password_login_enabled,token_version,
       email_confirmed_at,source_metadata,create_time,update_time,delete_flag,'auth-migration','auth-migration'
FROM account_import s WHERE delete_flag='N'
AND NOT EXISTS (SELECT 1 FROM nexent.user_account_t a WHERE a.user_id=s.user_id);
INSERT INTO account_import_conflicts (user_id,user_email,reason)
SELECT user_id,user_email,'Duplicate active email'
FROM nexent.user_account_t
WHERE delete_flag='N' AND lower(trim(user_email)) IN (
    SELECT lower(trim(user_email)) FROM nexent.user_account_t
    WHERE delete_flag='N' AND user_email IS NOT NULL
    GROUP BY lower(trim(user_email)) HAVING count(*)>1
);
INSERT INTO nexent.account_migration_exclusion_t (user_id,exclusion_reason)
SELECT user_id,'source_unavailable' FROM account_import WHERE source_inactive AND NOT orphan
ON CONFLICT (user_id) DO NOTHING;
CREATE TEMP TABLE account_import_warnings ON COMMIT DROP AS
SELECT unresolved.user_id, coalesce(a.user_email, s.user_email, p.email_value) AS user_email
FROM json_array_elements_text(pg_temp.inspect_local_accounts()->'unresolved_ids') AS unresolved(user_id)
LEFT JOIN nexent.user_account_t a ON a.user_id=unresolved.user_id
LEFT JOIN account_import s ON s.user_id=unresolved.user_id
LEFT JOIN pg_temp.account_migration_profiles p ON p.user_id=unresolved.user_id;

-- Preserve historical profiles whose membership columns were moved by the schema migration.
INSERT INTO nexent.user_account_t (user_id,user_email,user_roles,password_hash,password_hash_scheme,
                                  email_confirmed_at,source_metadata,delete_flag,created_by,updated_by)
SELECT w.user_id,w.user_email,coalesce(s.role_values,ARRAY[p.role_value]::varchar[],ARRAY[]::varchar[]),
       s.password_hash,s.password_hash_scheme,s.email_confirmed_at,coalesce(s.source_metadata,'{}'::jsonb),
       'Y','auth-migration','auth-migration'
FROM account_import_warnings w
LEFT JOIN account_import s ON s.user_id=w.user_id
LEFT JOIN pg_temp.account_migration_profiles p ON p.user_id=w.user_id AND p.role_value IS NOT NULL
WHERE NOT EXISTS (SELECT 1 FROM nexent.user_account_t a WHERE a.user_id=w.user_id);

INSERT INTO nexent.account_migration_exclusion_t (user_id,exclusion_reason)
SELECT user_id,'incomplete_source_coverage' FROM account_import_warnings
ON CONFLICT (user_id) DO NOTHING;
SET LOCAL nexent.account_import='off';
DO $warnings$
DECLARE account record;
BEGIN
    FOR account IN SELECT * FROM pg_temp.account_import_warnings ORDER BY user_id LOOP
        RAISE WARNING '[account-migration][warning] Incomplete account coverage %', row_to_json(account);
    END LOOP;
    FOR account IN SELECT * FROM pg_temp.account_import_conflicts ORDER BY user_id, reason LOOP
        RAISE WARNING '[account-migration][warning] % %', account.reason, row_to_json(account);
    END LOOP;
END
$warnings$;

-- Capture counters before the temporary tables are dropped. The runner emits
-- the receipt only after COMMIT (or ROLLBACK for a preview) and the final file.
SELECT json_build_object('source', (SELECT count(*) FROM pg_temp.account_source),
                         'inserted', count(*) FILTER (WHERE NOT existing AND delete_flag='N'),
                         'updated', count(*) FILTER (WHERE existing AND delete_flag='N'),
                         'skipped', count(*) FILTER (WHERE delete_flag='Y'),
                         'excluded_inactive', count(*) FILTER (WHERE delete_flag='Y'),
                         'disabled_orphans', count(*) FILTER (WHERE orphan),
                         'dry_run', :'account_preview'::boolean,
                         'committed', NOT :'account_preview'::boolean) AS account_result
FROM pg_temp.account_import
\gset
