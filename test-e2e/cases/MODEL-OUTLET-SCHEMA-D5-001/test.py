# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Actual PostgreSQL upgrade, idempotence and transactional recovery."""

import json
import subprocess
from contextlib import closing
from pathlib import Path

import psycopg2
import pytest
from sqlalchemy import select
from sqlalchemy.dialects import postgresql
from management.db.models import ConversationRecord, ModelRecord
from shared.postgres import migrated_database, run_migrations
from shared.postgres import postgres_connect_kwargs, postgres_scalar, postgres_sql

pytestmark = [pytest.mark.case_id("MODEL-OUTLET-SCHEMA-D5-001"), pytest.mark.stage("D5")]
ROOT = Path(__file__).resolve().parents[3]
COLUMNS = {
    "reasoning_supported": "boolean",
    "reasoning_controls": "jsonb",
    "native_tool_call_supported": "boolean",
    "structured_output_supported": "boolean",
    "temperature_supported": "boolean",
    "top_p_supported": "boolean",
    "input_modalities": "jsonb",
    "output_modalities": "jsonb",
    "enable_thinking": "boolean",
    "reasoning_effort": "character varying",
    "reasoning_budget_tokens": "integer",
    "protocol_id": "character varying",
    "resolved_profile": "jsonb",
    "profile_schema_version": "integer",
    "config_revision": "integer",
}


def prepare_previous_table():
    postgres_sql("TRUNCATE nexent.model_record_t CASCADE;")
    postgres_sql("ALTER TABLE nexent.model_record_t " + ", ".join(
        f'DROP COLUMN IF EXISTS "{name}"' for name in COLUMNS
    ) + ";")
    postgres_sql("""
        INSERT INTO nexent.model_record_t
        (model_name, model_factory, base_url, context_window_tokens,
         max_input_tokens, max_output_tokens, ssl_verify, temperature, top_p,
         extra_params, tenant_id, delete_flag)
        VALUES ('Exact/OLD', 'custom-provider', 'https://fixture.invalid/v1',
                200000, 180000, 20000, false, 0, 0,
                '{"enable_thinking":false,"vendor_limit":0}'::jsonb,
                'schema-test', 'N');
    """)
    return json.loads(postgres_scalar(
        "SELECT row_to_json(t) FROM nexent.model_record_t t;"
    ))


def metadata():
    return json.loads(postgres_scalar("""
        SELECT json_agg(json_build_object(
          'name', a.attname, 'type', format_type(a.atttypid, a.atttypmod),
          'not_null', a.attnotnull,
          'default', pg_get_expr(d.adbin, d.adrelid),
          'comment', col_description(a.attrelid, a.attnum)) ORDER BY a.attname)
        FROM pg_attribute a LEFT JOIN pg_attrdef d
          ON d.adrelid=a.attrelid AND d.adnum=a.attnum
        WHERE a.attrelid='nexent.model_record_t'::regclass
          AND a.attnum>0 AND NOT a.attisdropped;
    """))


def test_upgrade_preserves_values_and_repeats():
    with migrated_database(revision="v2.8.5") as target:
        before = prepare_previous_table()
        run_migrations(target.database, revision="v2.9.0")
        after = json.loads(postgres_scalar("SELECT row_to_json(t) FROM nexent.model_record_t t;"))
        assert {key: after[key] for key in before} == before
        assert after["config_revision"] == 1
        assert all(after[key] is None for key in COLUMNS if key != "config_revision")
        initial_metadata = metadata()
        fields = {field["name"]: field for field in initial_metadata}
        for name, expected_type in COLUMNS.items():
            field = fields[name]
            expected = "character varying(30)" if expected_type == "character varying" else expected_type
            assert field["type"] == expected
            assert field["not_null"] is (name == "config_revision")
            assert field["default"] == ("1" if name == "config_revision" else None)
            assert field["comment"] and field["comment"].isascii()
        run_migrations(target.database, revision="v2.9.0")
        assert metadata() == initial_metadata
        assert json.loads(postgres_scalar("SELECT row_to_json(t) FROM nexent.model_record_t t;")) == after


def test_failed_upgrade_rolls_back_and_recovers():
    with migrated_database(revision="v2.8.5") as target:
        before = prepare_previous_table()
        postgres_sql("""
            CREATE FUNCTION public.reject_outlet_extension() RETURNS event_trigger LANGUAGE plpgsql AS $$
            BEGIN
                IF EXISTS (SELECT 1 FROM pg_event_trigger_ddl_commands()
                           WHERE object_identity = 'nexent.model_record_t')
                   AND EXISTS (SELECT 1 FROM information_schema.columns
                               WHERE table_schema='nexent' AND table_name='model_record_t'
                                 AND column_name='config_revision') THEN
                    RAISE EXCEPTION 'Injected outlet schema failure';
                END IF;
            END $$;
            CREATE EVENT TRIGGER reject_outlet_extension ON ddl_command_end
                WHEN TAG IN ('ALTER TABLE') EXECUTE FUNCTION public.reject_outlet_extension();
        """)
        try:
            with pytest.raises(subprocess.CalledProcessError, match="Injected outlet schema failure"):
                run_migrations(target.database, revision="v2.9.0")
        finally:
            postgres_sql("DROP EVENT TRIGGER reject_outlet_extension; DROP FUNCTION public.reject_outlet_extension();")
        assert not set(COLUMNS).intersection(field["name"] for field in metadata())
        assert {key: json.loads(postgres_scalar("SELECT row_to_json(t) FROM nexent.model_record_t t;"))[key] for key in before} == before
        run_migrations(target.database, revision="v2.9.0")
        assert set(COLUMNS).issubset(field["name"] for field in metadata())
        restored = json.loads(postgres_scalar("SELECT row_to_json(t) FROM nexent.model_record_t t;"))
        assert {key: restored[key] for key in before} == before
        assert restored["config_revision"] == 1


@pytest.mark.parametrize("table_name", ["model_record_t", "conversation_record_t"])
def test_complete_deployment_schema_covers_orm_columns(table_name):
    """AC-04: the complete release covers every current ORM query column."""
    with migrated_database(revision="v2.8.5") as target:
        prepare_previous_table()
        postgres_sql("ALTER TABLE nexent.model_record_t "
                     "DROP COLUMN IF EXISTS http_headers, "
                     "DROP COLUMN IF EXISTS default_max_output_tokens;")
        postgres_sql("ALTER TABLE nexent.conversation_record_t "
                     "DROP COLUMN IF EXISTS selected_model_id, "
                     "DROP COLUMN IF EXISTS model_parameter_preferences, "
                     "DROP COLUMN IF EXISTS model_parameter_preferences_version;")
        run_migrations(target.database)
        model = ModelRecord if table_name == "model_record_t" else ConversationRecord
        statement = select(model).limit(0).compile(
            dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}
        )
        # A real server must accept every selected column, even with no data rows.
        with closing(psycopg2.connect(**postgres_connect_kwargs())) as connection:
            with connection, connection.cursor() as cursor:
                cursor.execute(str(statement))
        row = json.loads(postgres_scalar("SELECT row_to_json(t) FROM nexent.model_record_t t;"))
        assert row["http_headers"] == {}
        assert row["temperature"] == 0 and row["top_p"] == 0
        columns = json.loads(postgres_scalar("""
            SELECT json_object_agg(column_name, json_build_object(
              'type', data_type, 'nullable', is_nullable, 'default', column_default))
            FROM information_schema.columns WHERE table_schema='nexent'
              AND table_name='conversation_record_t';
        """))
        assert columns["selected_model_id"] == {"type": "integer", "nullable": "YES", "default": None}
        assert columns["model_parameter_preferences"]["default"] == "'{}'::jsonb"
        assert "model_parameter_preferences_version" not in columns
        run_migrations(target.database, replay=True)
        assert json.loads(postgres_scalar("SELECT row_to_json(t) FROM nexent.model_record_t t;")) == row

        # Exercise an earlier PR deployment with saved preferences and revisions.
        postgres_sql("""
            ALTER TABLE nexent.conversation_record_t
              ADD COLUMN model_parameter_preferences_version INTEGER NOT NULL DEFAULT 0;
            INSERT INTO nexent.conversation_record_t
              (conversation_title, selected_model_id, model_parameter_preferences,
               model_parameter_preferences_version, runtime_metadata_version,
               workbench_config_version, title_version)
            VALUES ('preference-upgrade-fixture', 17,
              '{"17":{"temperature":0,"enable_thinking":false}}'::jsonb, 11, 5, 7, 9);
        """)
        query = "SELECT row_to_json(t) FROM nexent.conversation_record_t t WHERE conversation_title='preference-upgrade-fixture';"
        before = json.loads(postgres_scalar(query))
        expected = {key: value for key, value in before.items() if key != "model_parameter_preferences_version"}
        for _ in range(2):
            run_migrations(target.database, replay=True)
            assert json.loads(postgres_scalar(query)) == expected
            assert postgres_scalar("""
                SELECT count(*) FROM information_schema.columns
                WHERE table_schema='nexent' AND table_name='conversation_record_t'
                  AND column_name='model_parameter_preferences_version';
            """) == "0"
            with closing(psycopg2.connect(**postgres_connect_kwargs())) as connection:
                with connection, connection.cursor() as cursor:
                    cursor.execute(str(statement))
