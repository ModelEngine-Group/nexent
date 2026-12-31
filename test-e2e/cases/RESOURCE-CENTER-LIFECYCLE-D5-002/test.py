# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Shipped upgrade runner and independent review submission migration."""

import json
from uuid import uuid4

import pytest

from resource_center.migration_scenario import run_migration_scenario
from shared.postgres import MigrationExecutionError


BASELINE = "a76f24a5e"
EARLY_REVIEW_RELEASE = "0716d2a1e"
SPLIT_RELEASE = "52bee7a7f11be88486ef49b20ade4c4772d210a5"
PREVIOUS_BUNDLE = "89e24bca1bbbb2263c1ba266d8aa971fe2b9d760"
RETIREMENT_MARKER = "__once_obsolete_skill_listings_retired_v1"
REVIEW_MARKER = "__once_resource_review_import_v1"
BUNDLE = "v2.10.0_merged_migrations.sql"


@pytest.mark.case_id("RESOURCE-CENTER-LIFECYCLE-D5-002")
@pytest.mark.stage("D5")
def test_additive_upgrade_and_legacy_protocol_compatibility():
    run_migration_scenario()


def seed_review_upgrade(target):
    """Prepare the complete pre-review release and controlled legacy submissions."""
    target.migrate(revision=BASELINE)
    actor = str(uuid4())
    target.sql(f"""
        INSERT INTO nexent.user_account_t(user_id,user_roles,user_email)
        VALUES ('{actor}',ARRAY['DEV'],'review-ledger@example.invalid');
        INSERT INTO nexent.user_tenant_t(user_id,tenant_id,delete_flag)
        VALUES ('{actor}','review-ledger-fixture','N');
        INSERT INTO nexent.ag_tenant_agent_t
            (agent_id,version_no,tenant_id,name,created_by,delete_flag)
        VALUES (424201,1,'review-ledger-fixture','legacy-agent','{actor}','N');
        INSERT INTO nexent.ag_skill_info_t
            (skill_id,skill_name,tenant_id,source,created_by,delete_flag)
        VALUES (424202,'legacy-skill','review-ledger-fixture','repository','{actor}','N');
        INSERT INTO nexent.ag_agent_repository_t
            (agent_id,version_no,name,agent_info_json,publisher_tenant_id,publisher_user_id,
             content,status,update_time,delete_flag)
        VALUES (424201,1,'legacy-agent','{{"agent_id":424201,"agent_info":{{}},"mcp_info":[]}}',
            'review-ledger-fixture','{actor}','legacy submission','pending_review','2026-01-02','N');
        INSERT INTO nexent.ag_skill_repository_t
            (skill_id,name,skill_info_json,skill_zip_base64,publisher_tenant_id,publisher_user_id,
             content,status,update_time,delete_flag)
        VALUES (424202,'legacy-skill','{{}}','UEsFBgAAAAAAAAAAAAAAAAAAAAAAAA==',
            'review-ledger-fixture','{actor}','legacy submission','pending_review','2026-01-02','N'),
            (424203,'obsolete-skill','{{}}','UEsFBgAAAAAAAAAAAAAAAAAAAAAAAA==',
            'review-ledger-fixture','{actor}','obsolete submission','pending_review','2026-01-02','N');
    """)
    return actor


def review_snapshot(target):
    return json.loads(target.sql("""
        SELECT coalesce(json_agg(to_jsonb(r) ORDER BY review_id),'[]'::json)
        FROM nexent.ag_resource_review_t r WHERE tenant_id='review-ledger-fixture';
    """))


def settle_reviews(target, actor):
    """Keep legacy snapshots after their sources change following a real decision."""
    assert len(review_snapshot(target)) == 2
    target.sql(f"""
        UPDATE nexent.ag_resource_review_t
        SET review_status=CASE WHEN resource_type='agent' THEN 'approved' ELSE 'rejected' END,
            reviewed_by='{actor}',reviewed_at='2026-01-03',review_comment='retained decision'
        WHERE tenant_id='review-ledger-fixture';
        UPDATE nexent.ag_tenant_agent_t SET delete_flag='Y' WHERE agent_id=424201;
    """)
    return review_snapshot(target)


def assert_review_markers(target):
    assert target.sql(f"""
        SELECT count(*) FROM nexent.schema_migrations
        WHERE migration_id IN ('{RETIREMENT_MARKER}','{REVIEW_MARKER}') AND status='applied';
    """) == "2"
    assert target.sql("""
        SELECT delete_flag FROM nexent.ag_skill_repository_t WHERE skill_id=424203;
    """) == "Y"
    assert target.sql("""
        SELECT count(*) FROM nexent.ag_resource_review_t WHERE source_resource_id=424203;
    """) == "0"


@pytest.mark.case_id("RESOURCE-CENTER-LIFECYCLE-D5-002")
@pytest.mark.stage("D5")
@pytest.mark.parametrize("history", [None, EARLY_REVIEW_RELEASE, SPLIT_RELEASE, PREVIOUS_BUNDLE],
                         ids=["fresh-bundle", "early-review-correction", "old-split-ledger", "previous-bundle-ledger"])
def test_complete_review_chain_preserves_decisions_on_replay(migration_postgres, history):
    target = migration_postgres
    actor = seed_review_upgrade(target)
    if history == EARLY_REVIEW_RELEASE:
        target.sql("""
            UPDATE nexent.ag_tenant_agent_t SET created_by='previous-source-owner' WHERE agent_id=424201;
            UPDATE nexent.ag_skill_info_t SET created_by='previous-source-owner' WHERE skill_id=424202;
            DELETE FROM nexent.ag_skill_repository_t WHERE skill_id=424203;
        """)
    target.migrate(revision=history)
    if history == EARLY_REVIEW_RELEASE:
        old_rows = review_snapshot(target)
        assert {row['submitted_user_id'] for row in old_rows} == {'previous-source-owner'}
        target.migrate()
        corrected = review_snapshot(target)
        assert [row['review_id'] for row in corrected] == [row['review_id'] for row in old_rows]
        assert {row['submitted_user_id'] for row in corrected} == {actor}
        target.sql(f"""
            INSERT INTO nexent.ag_skill_repository_t
                (skill_id,name,skill_info_json,skill_zip_base64,publisher_tenant_id,publisher_user_id,
                 content,status,update_time,delete_flag)
            VALUES (424203,'obsolete-skill','{{}}','UEsFBgAAAAAAAAAAAAAAAAAAAAAAAA==',
                'review-ledger-fixture','{actor}','obsolete submission','pending_review','2026-01-02','N');
        """)
    if history == SPLIT_RELEASE:
        query = """SELECT json_agg(to_jsonb(m) ORDER BY migration_id)
            FROM nexent.schema_migrations m WHERE migration_id IN
            ('v2.9.0_020_retire_obsolete_skill_listings.sql',
             'v2.9.1_004_review_preflight.sql','v2.9.1_005_resource_review_submissions.sql');"""
        old_receipts = json.loads(target.sql(query))
        assert len(old_receipts) == 3
        target.migrate()
        assert json.loads(target.sql(query)) == old_receipts
    before = settle_reviews(target, actor)
    target.migrate(replay=True)
    assert review_snapshot(target) == before
    assert_review_markers(target)
    ledger_query = """SELECT json_agg(to_jsonb(m) ORDER BY migration_id)
        FROM nexent.schema_migrations m WHERE migration_id <> '__init.sql';"""
    ledger = target.sql(ledger_query)
    assert "[sql-migrations] skip " in target.migrate()
    assert review_snapshot(target) == before
    # init.sql has an independently refreshed receipt on ordinary startup.
    assert json.loads(target.sql(ledger_query)) == json.loads(ledger)


@pytest.mark.case_id("RESOURCE-CENTER-LIFECYCLE-D5-002")
@pytest.mark.stage("D5")
def test_complete_review_chain_retry_after_committed_import(migration_postgres):
    target = migration_postgres
    actor = seed_review_upgrade(target)
    target.sql("""
        CREATE FUNCTION public.reject_post_review_stage() RETURNS event_trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF to_regclass('nexent.ag_resource_review_t') IS NOT NULL THEN
                IF (SELECT count(*) FROM nexent.ag_resource_review_t
                    WHERE tenant_id='review-ledger-fixture') = 2 THEN
                    RAISE EXCEPTION 'review-ledger-fixture: after committed import';
                END IF;
            END IF;
        END; $$;
        CREATE EVENT TRIGGER reject_post_review_stage ON ddl_command_end
        WHEN TAG IN ('ALTER TABLE') EXECUTE FUNCTION public.reject_post_review_stage();
    """)
    with pytest.raises(MigrationExecutionError, match='after committed import'):
        target.migrate()
    assert target.sql(f"SELECT count(*) FROM nexent.schema_migrations WHERE migration_id='{BUNDLE}';") == "0"
    assert_review_markers(target)
    before = settle_reviews(target, actor)
    target.sql("DROP EVENT TRIGGER reject_post_review_stage; DROP FUNCTION public.reject_post_review_stage();")
    target.migrate()
    assert review_snapshot(target) == before
    assert_review_markers(target)
    assert target.sql(f"SELECT count(*) FROM nexent.schema_migrations WHERE migration_id='{BUNDLE}';") == "1"


@pytest.mark.case_id("RESOURCE-CENTER-LIFECYCLE-D5-002")
@pytest.mark.stage("D5")
def test_complete_review_chain_failed_import_does_not_record_completion(migration_postgres):
    target = migration_postgres
    seed_review_upgrade(target)
    target.sql("""
        CREATE FUNCTION public.reject_fixture_review_insert() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN RAISE EXCEPTION 'review-ledger-fixture: review insert failed'; END; $$;
        CREATE FUNCTION public.attach_fixture_review_fault() RETURNS event_trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF to_regclass('nexent.ag_resource_review_t') IS NOT NULL THEN
                EXECUTE 'CREATE TRIGGER reject_fixture_review_insert BEFORE INSERT ON nexent.ag_resource_review_t
                         FOR EACH ROW EXECUTE FUNCTION public.reject_fixture_review_insert()';
            END IF;
        END; $$;
        CREATE EVENT TRIGGER attach_fixture_review_fault ON ddl_command_end
        WHEN TAG IN ('CREATE TABLE') EXECUTE FUNCTION public.attach_fixture_review_fault();
    """)
    with pytest.raises(MigrationExecutionError, match='invalid review submissions'):
        target.migrate()
    assert target.sql(f"SELECT count(*) FROM nexent.schema_migrations WHERE migration_id IN ('{REVIEW_MARKER}','{BUNDLE}');") == "0"
    assert target.sql("SELECT to_regclass('nexent.ag_resource_review_t') IS NULL;") == "t"
    assert target.sql(f"SELECT count(*) FROM nexent.schema_migrations WHERE migration_id='{RETIREMENT_MARKER}';") == "1"
    target.sql("""
        DROP EVENT TRIGGER attach_fixture_review_fault;
        DROP FUNCTION public.attach_fixture_review_fault();
        DROP FUNCTION public.reject_fixture_review_insert();
        UPDATE nexent.ag_agent_repository_t SET agent_info_json='{}' WHERE agent_id=424201;
    """)
    with pytest.raises(MigrationExecutionError, match='invalid review submissions'):
        target.migrate()
    assert target.sql(f"SELECT count(*) FROM nexent.schema_migrations WHERE migration_id='{REVIEW_MARKER}';") == "0"
    target.sql("""UPDATE nexent.ag_agent_repository_t
        SET agent_info_json='{"agent_id":424201,"agent_info":{},"mcp_info":[]}' WHERE agent_id=424201;""")
    target.migrate()
    assert len(review_snapshot(target)) == 2
    assert {row['review_status'] for row in review_snapshot(target)} == {'pending_review'}
    assert_review_markers(target)
