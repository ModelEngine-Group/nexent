# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Consolidated SQL proves provider/password identities and final-state uniqueness."""

from uuid import uuid4

import bcrypt
import psycopg2
import pytest
import subprocess

from account_fixture import import_users
from local_auth import disposable_database, prepare_legacy, migrate_dsn, migrate_connection


def assert_consolidated_schema(root, capsys):
    dual_id, banned_id = str(uuid4()), str(uuid4())
    encoded = bcrypt.hashpw(b"OriginalPassword123", bcrypt.gensalt(rounds=4)).decode()
    for conflict in (False, True):
        with disposable_database() as dsn:
            prepare_legacy(dsn)
            with psycopg2.connect(dsn) as connection, connection.cursor() as cursor:
                members = [
                    ("cas-only", "USER", "cas@example.com", "N"),
                    ("oauth-only", "DEV", "oauth@example.com", "N"),
                    (dual_id, "ADMIN", "dual@example.com", "N"),
                    (banned_id, "USER", "cas@example.com", "N"),
                    ("deleted-binding", "USER", "gone@example.com", "N"),
                    ("deleted-member", "USER", "old@example.com", "Y"),
                ]
                if conflict:
                    members.append(("duplicate-cas", "USER", "cas@example.com", "N"))
                cursor.executemany("INSERT INTO nexent.user_tenant_t (user_id,tenant_id,user_role,user_email,delete_flag) VALUES (%s,'tenant',%s,%s,%s)", members)
                bindings = [(uid, "cas" if uid.startswith("cas") else "github", uid, "Y" if uid == "deleted-binding" else "N") for uid, _, _, _ in members]
                cursor.executemany("INSERT INTO nexent.user_oauth_account_t (user_id,provider,provider_user_id,delete_flag) VALUES (%s,%s,%s,%s)", bindings)
            rows = [
                {"id": dual_id, "email": "dual@example.com", "encrypted_password": encoded, "raw_user_meta_data": {"provider": "cas"}},
                {"id": banned_id, "email": "cas@example.com", "banned_until": "2999-01-01T00:00:00Z"},
            ]
            with psycopg2.connect(dsn) as connection, connection.cursor() as cursor:
                import_users(connection, rows, dry_run=False)
                # A revoked binding cannot enable login, but the account profile survives.
                warning = capsys.readouterr().err
                assert "[warning]" in warning and "deleted-binding" in warning and "gone@example.com" in warning
                cursor.execute("SELECT user_id,user_roles,password_login_enabled,password_hash,delete_flag FROM nexent.user_account_t ORDER BY user_id")
                accounts = {r[0]: r[1:] for r in cursor.fetchall()}
                expected_accounts = {
                    "cas-only": (["USER"], False, None, "N"),
                    "oauth-only": (["DEV"], False, None, "N"),
                    "deleted-binding": (["USER"], False, None, "Y"),
                    dual_id: (["ADMIN"], True, encoded, "N"),
                    banned_id: (["USER"], False, None, "Y"),
                }
                if conflict:
                    assert "Duplicate active email" in warning and "cas@example.com" in warning
                    assert "cas-only" in warning and "duplicate-cas" in warning
                    expected_accounts["duplicate-cas"] = (["USER"], False, None, "N")
                assert accounts == expected_accounts
                cursor.execute("SELECT delete_flag FROM nexent.user_tenant_t WHERE user_id='deleted-binding'")
                assert cursor.fetchone() == ("N",)
                cursor.execute("SELECT count(*) FROM nexent.user_oauth_account_t")
                assert cursor.fetchone()[0] == len(bindings)
                cursor.execute("UPDATE nexent.user_account_t SET delete_flag='Y',token_version=8,updated_by='operator' WHERE user_id='cas-only'")
                # Conflict replay is exercised by the deployment SQL runner.
                if not conflict:
                    migrate_connection(connection, replay=True)
                    migrate_connection(connection, replay=True)
                cursor.execute("SELECT delete_flag,token_version,updated_by FROM nexent.user_account_t WHERE user_id='cas-only'")
                assert cursor.fetchone() == ("Y", 8, "operator")
                cursor.execute("SELECT count(*) FROM information_schema.columns WHERE table_schema='nexent' AND table_name='user_account_t' AND column_name='account_status'")
                assert cursor.fetchone()[0] == 0
            with psycopg2.connect(dsn) as connection, connection.cursor() as cursor:
                cursor.execute("SELECT to_regclass('pg_temp.account_migration_profiles')")
                assert cursor.fetchone()[0] is None


def assert_legacy_account_columns(root):
    with disposable_database() as dsn:
        prepare_legacy(dsn)
        migrate_dsn(dsn, revision="v2.9.0")
        with psycopg2.connect(dsn) as connection, connection.cursor() as cursor:
            cursor.execute("""ALTER TABLE nexent.user_account_t RENAME COLUMN user_email TO email;
                ALTER TABLE nexent.user_account_t ADD COLUMN account_status varchar(30) DEFAULT 'active';
                ALTER TABLE nexent.user_tenant_t ADD COLUMN user_role varchar(30), ADD COLUMN user_email varchar(255);
                INSERT INTO nexent.user_tenant_t (user_id,tenant_id,user_role,user_email,delete_flag)
                  VALUES ('legacy','tenant','DEV','legacy@example.com','N');""")
            cursor.execute("INSERT INTO nexent.user_account_t (user_id,email,user_roles,password_hash,token_version,updated_by) VALUES ('legacy','legacy@example.com',ARRAY['DEV']::varchar[],'retained-opaque-hash',7,'operator')")
            cursor.execute("INSERT INTO nexent.user_account_t (user_id,email,account_status,delete_flag,source_metadata) VALUES ('disabled','disabled@example.com','disabled','N','{\"credential_migration_pending\":true}'),('deleted','deleted@example.com','active','Y','{}')")
            migrate_connection(connection, replay=True)
            migrate_connection(connection, replay=True)
            cursor.execute("SELECT user_roles,user_email,password_hash,token_version,delete_flag FROM nexent.user_account_t WHERE user_id='legacy'")
            assert cursor.fetchone() == (['DEV'],'legacy@example.com','retained-opaque-hash',7,'N')
            cursor.execute("SELECT user_id,delete_flag,source_metadata FROM nexent.user_account_t WHERE user_id IN ('deleted','disabled') ORDER BY user_id")
            assert cursor.fetchall() == [('deleted','Y',{}),('disabled','Y',{})]
            cursor.execute("SELECT column_name FROM information_schema.columns WHERE table_schema='nexent' AND table_name='user_account_t'")
            columns = {r[0] for r in cursor.fetchall()}
            assert 'user_email' in columns and not {'email','account_status'} & columns
            cursor.execute("ALTER TABLE nexent.user_account_t ADD COLUMN email varchar(255); UPDATE nexent.user_account_t SET email='conflict@example.com' WHERE user_id='legacy'")
        with psycopg2.connect(dsn) as connection, connection.cursor() as cursor:
            migrate_connection(connection, replay=True)
        with psycopg2.connect(dsn) as connection, connection.cursor() as cursor:
            cursor.execute("SELECT user_email,source_metadata->>'legacy_account_email',password_hash FROM nexent.user_account_t WHERE user_id='legacy'")
            assert cursor.fetchone() == ('legacy@example.com','conflict@example.com','retained-opaque-hash')
            cursor.execute("SELECT count(*) FROM information_schema.columns WHERE table_schema='nexent' AND table_name='user_account_t' AND column_name='email'")
            assert cursor.fetchone() == (0,)
