# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Exercise the operator CLI and shared draft edit against disposable PostgreSQL."""

import json
import os
from pathlib import Path
import subprocess
import sys
import time
from uuid import uuid4

import pytest
from sqlalchemy import URL, create_engine, select, text
from sqlalchemy.orm import Session, sessionmaker

from contracts.errors.exceptions import ResourceBindingError
from contracts.agent.tool import ToolInstanceInfoRequest
from infrastructure.rdb.client import db_client
from infrastructure.rdb.orm import as_dict
from infrastructure.rdb.tenant_config_record import TenantConfig
from infrastructure.system_configuration.models import RESOURCE_DENYLIST_KEY, SystemConfiguration
from management.db.models import AgentInfo, SkillInfo, SkillInstance, SkillToolRelation, ToolInfo, ToolInstance
from management.services.skill.shared_tool import save_scoped_tool, validate_publication

from shared.merged_migrations import merged_migration_sql

ROOT = Path(__file__).resolve().parents[3]
CLI = ROOT / "deploy/sql/tools/migrate_official_skill_drafts.py"
ARCHIVES = ROOT / "deploy/docker/assets/official-skills-zip"
TENANT = "isolated-skill-tenant"
OTHER = "isolated-unrelated-tenant"
PACKAGE = "search-web-tavily"
SECRET = "synthetic-fixture-secret-" + uuid4().hex
pytestmark = [pytest.mark.case_id("SKILL-DRAFT-MIGRATION-D5-001"), pytest.mark.stage("D5")]


def docker(*args):
    return subprocess.run(["docker", *args], capture_output=True, check=True, timeout=30, text=True).stdout.strip()


@pytest.fixture
def postgres(monkeypatch, tmp_path):
    name = "nexent-skill-draft-d5-" + uuid4().hex[:12]
    docker("run", "--detach", "--name", name, "--publish", "127.0.0.1::5432",
           "-e", "POSTGRES_PASSWORD=" + SECRET, "postgres:15-alpine")
    engine = None
    try:
        port = int(docker("port", name, "5432/tcp").rsplit(":", 1)[1])
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            ready = subprocess.run(["docker", "exec", name, "pg_isready", "-h", "127.0.0.1", "-U", "postgres"],
                                   capture_output=True, timeout=6)
            if ready.returncode == 0:
                break
            time.sleep(0.3)
        else:
            pytest.fail("Isolated PostgreSQL did not become ready")

        engine = create_engine(URL.create(
            "postgresql", username="postgres", password=SECRET, host="127.0.0.1", port=port, database="postgres",
        ), hide_parameters=True)
        sessions = sessionmaker(engine)
        monkeypatch.setattr(db_client, "session_maker", sessions)
        with engine.begin() as db:
            db.execute(text("CREATE SCHEMA nexent"))
            for model in (AgentInfo, ToolInfo, ToolInstance, SkillInfo, SkillInstance, SkillToolRelation,
                          TenantConfig, SystemConfiguration):
                model.__table__.create(db)
            db.execute(text("ALTER TABLE nexent.ag_tool_instance_t DROP COLUMN is_skill_dependency_only"))
            db.execute(text("ALTER TABLE nexent.ag_skill_instance_t DROP COLUMN uses_shared_tool_config"))
            db.execute(text("ALTER TABLE nexent.ag_skill_instance_t DROP COLUMN selected_tool_ids"))
            migration = ROOT / "deploy/sql/migrations/v2.9.2_001_skill_tool_binding.sql"
            ddl = merged_migration_sql(migration.name)
            db.exec_driver_sql(ddl)
            db.exec_driver_sql(ddl)
            assert db.execute(text(
                "SELECT udt_name, is_nullable FROM information_schema.columns "
                "WHERE table_schema='nexent' AND table_name='ag_skill_instance_t' AND column_name='selected_tool_ids'"
            )).one() == ("_int4", "YES")
            assert db.execute(text("SELECT count(*) FROM information_schema.columns "
                                   "WHERE table_schema='nexent' AND column_name IN "
                                   "('is_skill_dependency_only','uses_shared_tool_config')")).scalar_one() == 2

        def command(*flags, expect=0, read_only=False):
            env = {**os.environ, "POSTGRES_HOST": "127.0.0.1", "POSTGRES_PORT": str(port), "POSTGRES_DB": "postgres",
                   "POSTGRES_USER": "postgres", "NEXENT_POSTGRES_PASSWORD": SECRET, "SKILLS_PATH": str(tmp_path / "skills")}
            if read_only:
                env["PGOPTIONS"] = "-c default_transaction_read_only=on"
            result = subprocess.run(
                [sys.executable, str(CLI), "--tenant", TENANT, "--package", PACKAGE,
                 "--archive-dir", str(ARCHIVES), *flags],
                env=env, cwd=ROOT, capture_output=True, encoding="utf-8", timeout=35,
            )
            assert SECRET not in result.stdout and SECRET not in result.stderr
            expected_codes = expect if isinstance(expect, tuple) else (expect,)
            assert result.returncode in expected_codes, result.stdout + result.stderr
            if expect == 2:
                return result.stderr
            return json.loads(result.stdout)

        yield engine, command
    finally:
        if engine is not None:
            engine.dispose()
        docker("rm", "--force", name)
        assert name not in docker("ps", "--all", "--filter", "name=" + name, "--format", "{{.Names}}").splitlines()


def tool_definition(tool_id, tenant):
    return ToolInfo(tool_id=tool_id, name="tavily_search", source="local", author=tenant, is_available=True, params=[
        {"name": "tavily_api_key", "type": "string", "optional": False},
        {"name": "max_results", "type": "integer", "default": 5, "constraints": {"ge": 0}},
        {"name": "image_filter", "type": "boolean", "default": True},
    ])


def skill_definition(skill_id, tenant, *, name=PACKAGE, tool_id=70, verified=True):
    return [
        SkillInfo(skill_id=skill_id, tenant_id=tenant, skill_name=name, source="official" if verified else "custom"),
        SkillToolRelation(skill_id=skill_id, tool_id=tool_id),
    ]


def add_draft(db, agent_id, config, *, skill_id=50, enabled=True, tenant=TENANT):
    db.add(AgentInfo(agent_id=agent_id, tenant_id=tenant, version_no=0, created_by="owner"))
    if skill_id is not None:
        db.add(SkillInstance(agent_id=agent_id, tenant_id=tenant, skill_id=skill_id, config_values=config,
                             enabled=enabled, version_no=0))


def add_tool(db, agent_id, params, *, enabled=True, version_no=0, tool_id=70, tenant=TENANT):
    db.add(ToolInstance(agent_id=agent_id, tenant_id=tenant, tool_id=tool_id, enabled=enabled, params=params,
                        version_no=version_no))


def snapshot(engine):
    with Session(engine) as db:
        return {
            "skills": [as_dict(row) for row in db.scalars(select(SkillInstance).order_by(
                SkillInstance.skill_instance_id, SkillInstance.version_no,
            ))],
            "tools": [as_dict(row) for row in db.scalars(select(ToolInstance).order_by(
                ToolInstance.tool_instance_id, ToolInstance.version_no,
            ))],
        }


def rows_for(snapshot, ids):
    return {table: [row for row in rows if row["agent_id"] in ids or row["version_no"] > 0]
            for table, rows in snapshot.items()}


def publication_guard(engine, agent_id):
    with Session(engine) as db:
        skills = db.scalars(select(SkillInstance).where(SkillInstance.agent_id == agent_id,
                                                       SkillInstance.tenant_id == TENANT,
                                                       SkillInstance.version_no == 0))
        validate_publication(db, TENANT, agent_id, [as_dict(skill) for skill in skills])


def test_migration_and_compatibility_rollback(postgres, monkeypatch):
    engine, command = postgres
    with Session(engine) as db, db.begin():
        db.add_all([tool_definition(70, TENANT), tool_definition(71, OTHER)])
        db.add_all(skill_definition(50, TENANT))
        db.add_all(skill_definition(51, TENANT, name=PACKAGE + "_1", verified=False))
        db.add_all(skill_definition(52, OTHER, tool_id=71))
        db.add_all(skill_definition(53, TENANT, name=PACKAGE + "_2", tool_id=71))
        db.add_all(skill_definition(54, TENANT, name=PACKAGE + "_3"))
        db.add(TenantConfig(tenant_id=TENANT, config_key=RESOURCE_DENYLIST_KEY,
                            config_value=json.dumps({"resource_refs": ["skill:54"]})))
        add_draft(db, 1, {"tavily_api_key": SECRET, "max_results": 0, "image_filter": False, "other": "keep"})
        add_draft(db, 2, {"tavily_api_key": SECRET + "-legacy", "max_results": 9, "image_filter": False})
        add_tool(db, 2, {"tavily_api_key": SECRET, "image_filter": False})
        add_draft(db, 3, {"tavily_api_key": SECRET, "max_results": 8})
        add_tool(db, 3, {"max_results": 11}, enabled=False)
        add_draft(db, 4, {})
        add_draft(db, 5, {"tavily_api_key": SECRET})
        add_tool(db, 5, {"tavily_api_key": SECRET})
        add_tool(db, 5, {"tavily_api_key": SECRET}, enabled=False)
        add_draft(db, 6, {"tavily_api_key": SECRET}, skill_id=51)
        add_draft(db, 7, {}, skill_id=None)
        add_tool(db, 7, {"tavily_api_key": SECRET})
        add_draft(db, 8, {}, enabled=False)
        add_draft(db, 9, {"tavily_api_key": SECRET, "max_results": 6}, tenant=OTHER, skill_id=52)
        add_tool(db, 9, {"tavily_api_key": SECRET}, tenant=OTHER, tool_id=71)
        add_draft(db, 10, {"tavily_api_key": SECRET}, skill_id=53)
        add_draft(db, 11, {"tavily_api_key": SECRET}, skill_id=54)
        db.add(SkillInstance(agent_id=1, tenant_id=TENANT, skill_id=50, version_no=2, enabled=True,
                             config_values={"tavily_api_key": SECRET, "max_results": 3}))
        add_tool(db, 1, {"tavily_api_key": SECRET, "max_results": 3}, version_no=2)
    before = snapshot(engine)
    with pytest.raises(ResourceBindingError, match="official_skill_requires_tool"):
        publication_guard(engine, 1)
    preview = {row["agent_id"]: row for row in command(expect=1, read_only=True)["rows"]}
    assert preview[1]["status"] == "would_migrate"
    assert preview[2]["conflict_fields"] == ["max_results", "tavily_api_key"]
    assert preview[3]["status"] == "would_migrate"
    assert preview[4]["fields"] == ["tavily_api_key"]
    assert preview[5]["reason"] == "duplicate_resource_binding"
    assert 6 not in preview
    assert preview[8]["status"] == "skill_disabled"
    assert 10 not in preview and 11 not in preview
    assert 7 not in preview and 9 not in preview
    assert snapshot(engine) == before

    applied = command("--apply", "--actor", "migration-fixture", expect=1)
    assert {row["agent_id"] for row in applied["rows"] if row["status"] == "migrated"} == {1, 2, 3}
    migrated = snapshot(engine)
    scoped = command("--agent-id", "1", read_only=True)
    assert [row["agent_id"] for row in scoped["rows"]] == [1]
    assert rows_for(migrated, range(4, 12)) == rows_for(before, range(4, 12))
    publication_guard(engine, 1)
    with pytest.raises(ResourceBindingError, match="official_skill_requires_tool"):
        publication_guard(engine, 4)
    expected = {
        1: {"tavily_api_key": SECRET, "max_results": 0, "image_filter": False},
        2: {"tavily_api_key": SECRET, "image_filter": False},
        3: {"tavily_api_key": SECRET, "max_results": 8},
    }
    for agent_id, params in expected.items():
        explicit, = [row for row in migrated["tools"] if row["agent_id"] == agent_id and row["version_no"] == 0]
        bound, = [row for row in migrated["skills"] if row["agent_id"] == agent_id and row["version_no"] == 0]
        assert explicit["enabled"] and explicit["params"] == params
        assert explicit["is_skill_dependency_only"] is (agent_id != 2)
        assert bound["uses_shared_tool_config"]
        assert bound["config_values"] == ({"other": "keep"} if agent_id == 1 else None)
    repeated = command("--apply", "--actor", "repeated", expect=1)
    assert {row["agent_id"] for row in repeated["rows"] if row["status"] == "already_shared"} == {1, 2, 3}
    assert snapshot(engine) == migrated

    save_scoped_tool(ToolInstanceInfoRequest(tool_id=70, agent_id=1, enabled=True,
                                           params={"max_results": 15, "tavily_api_key": SECRET + "-rotated"}),
                     TENANT, "later-editor")
    edited = snapshot(engine)
    publication_guard(engine, 1)
    rollback_preview = command("--rollback", read_only=True)
    assert len(rollback_preview["rows"]) == 3
    assert all(row["status"] == "would_restore" for row in rollback_preview["rows"])
    assert snapshot(engine) == edited
    restored = command("--rollback", "--apply", "--actor", "restore-fixture")
    assert len(restored["rows"]) == 3 and all(row["status"] == "restored" for row in restored["rows"])
    after = snapshot(engine)
    assert after["tools"] == edited["tools"]
    publication_guard(engine, 1)
    assert rows_for(after, range(4, 12)) == rows_for(before, range(4, 12))
    for row in after["skills"]:
        if row["agent_id"] in {1, 2, 3} and row["version_no"] == 0:
            assert not row["uses_shared_tool_config"] and "tavily_api_key" not in row["config_values"]
    first, = [row for row in after["skills"] if row["agent_id"] == 1 and row["version_no"] == 0]
    assert first["config_values"] == {"other": "keep", "max_results": 15, "image_filter": False}
    assert command("--rollback", "--apply", "--actor", "repeated")["rows"] == []
    assert snapshot(engine) == after


def test_failed_draft_rolls_back_and_allows_retry(postgres):
    engine, command = postgres
    with Session(engine) as db, db.begin():
        db.add(tool_definition(70, TENANT))
        db.add_all(skill_definition(50, TENANT))
        for agent_id in (21, 22):
            add_draft(db, agent_id, {"tavily_api_key": SECRET, "max_results": 8})
        db.execute(text("""
            CREATE FUNCTION nexent.reject_fixture_update() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN
                IF NEW.agent_id = 21 THEN RAISE EXCEPTION 'fixture rejects second write'; END IF;
                RETURN NEW;
            END;
            $$;
            CREATE TRIGGER reject_fixture_update BEFORE UPDATE ON nexent.ag_skill_instance_t
              FOR EACH ROW EXECUTE FUNCTION nexent.reject_fixture_update();
        """))
    before = snapshot(engine)
    result = {row["agent_id"]: row for row in command("--apply", "--actor", "migration-fixture", expect=1)["rows"]}
    assert result[21]["reason"] == "database_error" and result[22]["status"] == "migrated"
    assert rows_for(snapshot(engine), {21}) == rows_for(before, {21})
    with engine.begin() as db:
        db.execute(text("DROP TRIGGER reject_fixture_update ON nexent.ag_skill_instance_t"))
    retried = command("--apply", "--actor", "migration-fixture")
    assert [row["status"] for row in retried["rows"]] == ["migrated", "already_shared"]


@pytest.mark.parametrize("state,reason", [
    ("custom", None), ("numbered", None), ("foreign", "official_skill_dependency_unavailable"),
    ("blocked", "resource_blocked"),
])
def test_canonical_skill_eligibility(postgres, state, reason):
    engine, command = postgres
    with Session(engine) as db, db.begin():
        db.add(tool_definition(70, OTHER if state == "foreign" else TENANT))
        name = PACKAGE + "_1" if state == "numbered" else PACKAGE
        db.add_all(skill_definition(50, TENANT, name=name, verified=state != "custom"))
        add_draft(db, 1, {"tavily_api_key": SECRET})
        if state == "blocked":
            db.add(TenantConfig(tenant_id=TENANT, config_key=RESOURCE_DENYLIST_KEY,
                                config_value=json.dumps({"resource_refs": ["skill:50"]})))
    before = snapshot(engine)
    rows = command("--apply", "--actor", "fixture", expect=1 if reason else 0)["rows"]
    if reason:
        assert len(rows) == 1 and rows[0]["reason"] == reason
    else:
        assert rows == []
    assert snapshot(engine) == before
