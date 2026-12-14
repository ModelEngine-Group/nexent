# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Exercise the operator CLI and shared draft edit against disposable PostgreSQL."""

from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
from uuid import uuid4
from zipfile import ZipFile

import pytest
from sqlalchemy import URL, create_engine, select, text
from sqlalchemy.orm import Session, sessionmaker

from contracts.constants import environment
from contracts.errors.exceptions import AppException, ResourceBindingError
from contracts.tool import ToolInstanceInfoRequest
from infrastructure.rdb.client import db_client
from infrastructure.rdb.orm import as_dict
from infrastructure.rdb.tenant_config_record import TenantConfig
from infrastructure.system_configuration.models import RESOURCE_DENYLIST_KEY, SystemConfiguration
from management.db.models import AgentInfo, SkillInfo, SkillInstance, SkillToolRelation, ToolInfo, ToolInstance
from management.db.skill.repository import create_skill
from management.services.skill.shared_tool import save_scoped_tool, validate_publication
from nexent.skills.skill_loader import SkillLoader

ROOT = Path(__file__).resolve().parents[3]
CLI = ROOT / "backend/scripts/migrate_official_skill_drafts.py"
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
    scope = f"{TENANT}/{PACKAGE}"
    monkeypatch.setenv("OFFICIAL_SKILL_SHARED_WRITE_SCOPE", scope)
    monkeypatch.setattr(environment, "OFFICIAL_SKILL_SHARED_WRITE_SCOPE", scope)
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
            db.execute(text("ALTER TABLE nexent.ag_skill_info_t DROP COLUMN official_package"))
            db.execute(text("ALTER TABLE nexent.ag_skill_instance_t DROP COLUMN uses_shared_tool_config"))
            db.execute(text("ALTER TABLE nexent.ag_skill_instance_t DROP COLUMN selected_tool_ids"))
            for pattern in ("*_official_skill_package.sql", "*_official_skill_selected_tools.sql"):
                migration, = (ROOT / "deploy/sql/migrations").glob(pattern)
                ddl = migration.read_text(encoding="utf-8")
                db.exec_driver_sql(ddl)
                db.exec_driver_sql(ddl)
            assert db.execute(text(
                "SELECT udt_name, is_nullable FROM information_schema.columns "
                "WHERE table_schema='nexent' AND table_name='ag_skill_instance_t' AND column_name='selected_tool_ids'"
            )).one() == ("_int4", "YES")
            assert db.execute(text("SELECT count(*) FROM information_schema.columns "
                                   "WHERE table_schema='nexent' AND column_name IN "
                                   "('official_package','uses_shared_tool_config')")).scalar_one() == 2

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
    digest = {"name": PACKAGE, "sha256": "1" * 64} if verified else None
    return [
        SkillInfo(skill_id=skill_id, tenant_id=tenant, skill_name=name, source="official", official_package=digest),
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
    assert preview[6]["reason"] == "unverified_official_skill"
    assert preview[8]["status"] == "skill_disabled"
    assert preview[10]["reason"] == "official_skill_dependency_unavailable"
    assert preview[11]["reason"] == "resource_blocked"
    assert 7 not in preview and 9 not in preview
    assert snapshot(engine) == before

    with monkeypatch.context() as rollout:
        rollout.setenv("OFFICIAL_SKILL_SHARED_WRITE_SCOPE", f"{OTHER}/*")
        denied = {row["agent_id"]: row for row in command("--apply", "--actor", "migration-fixture", expect=1)["rows"]}
        assert denied[1]["reason"] == "official_skill_rollout_disabled"
        assert snapshot(engine) == before

    applied = command("--apply", "--actor", "migration-fixture", expect=1)
    assert {row["agent_id"] for row in applied["rows"] if row["status"] == "migrated"} == {1, 2, 3}
    migrated = snapshot(engine)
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
        assert bound["uses_shared_tool_config"]
        assert bound["config_values"] == ({"other": "keep"} if agent_id == 1 else None)
    repeated = command("--apply", "--actor", "repeated", expect=1)
    assert {row["agent_id"] for row in repeated["rows"] if row["status"] == "already_shared"} == {1, 2, 3}
    assert snapshot(engine) == migrated

    save_scoped_tool(ToolInstanceInfoRequest(tool_id=70, agent_id=1, enabled=True,
                                           params={"max_results": 15, "tavily_api_key": SECRET + "-rotated"}),
                     TENANT, "later-editor")
    edited = snapshot(engine)
    monkeypatch.setenv("OFFICIAL_SKILL_SHARED_WRITE_SCOPE", "")
    monkeypatch.setattr(environment, "OFFICIAL_SKILL_SHARED_WRITE_SCOPE", "")
    with pytest.raises(ResourceBindingError, match="official_skill_rollout_disabled"):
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


def legacy_definition(root, skill_id, name, *, tenant=TENANT, source="official", changed_file=False, changed_db=False):
    directory = root / tenant / name
    with ZipFile(ARCHIVES / f"{PACKAGE}.zip") as archive:
        for entry in archive.infolist():
            if entry.is_dir():
                continue
            relative = entry.filename.removeprefix(f"{PACKAGE}/")
            path = directory / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            content = archive.read(entry)
            if relative == "SKILL.md" and name != PACKAGE:
                content = re.sub(rb"(?m)^name:[^\r\n]+", f'name: "{name}"'.encode("utf-8"), content, count=1)
            path.write_bytes(content)
    manifest = SkillLoader.parse((directory / "SKILL.md").read_text(encoding="utf-8"))
    if changed_file:
        (directory / "local-notes.txt").write_text("legacy customization", encoding="utf-8")
    return SkillInfo(
        skill_id=skill_id, tenant_id=tenant, skill_name=name, source=source, skill_tags=manifest.get("tags"),
        skill_description=manifest["description"], skill_content="changed" if changed_db else manifest["content"],
    )


def provenance_snapshot(engine):
    with Session(engine) as db:
        return (
            [as_dict(row) for row in db.scalars(select(SkillInfo).order_by(SkillInfo.skill_id))],
            [as_dict(row) for row in db.scalars(select(SkillToolRelation).order_by(SkillToolRelation.rel_id))],
        )


def test_historical_provenance_requires_reviewed_exact_bundle(postgres, tmp_path):
    engine, command = postgres
    root = tmp_path / "skills"
    with Session(engine) as db, db.begin():
        db.add_all([tool_definition(70, TENANT), tool_definition(71, OTHER)])
        db.add(legacy_definition(root, 60, PACKAGE, source="custom"))
        db.add(legacy_definition(root, 61, f"{PACKAGE}_1"))
        db.add(legacy_definition(root, 62, f"{PACKAGE}_2", changed_file=True))
        db.add(legacy_definition(root, 63, f"{PACKAGE}_3"))
        db.add(legacy_definition(root, 64, f"{PACKAGE}_4"))
        db.add(legacy_definition(root, 65, f"{PACKAGE}_5", changed_db=True))
        db.add(legacy_definition(root, 66, f"{PACKAGE}_6"))
        db.add(legacy_definition(root, 67, PACKAGE, tenant=OTHER))
        db.add_all([
            SkillToolRelation(skill_id=63, tool_id=70), SkillToolRelation(skill_id=63, tool_id=70),
            SkillToolRelation(skill_id=64, tool_id=71), SkillToolRelation(skill_id=66, tool_id=70),
        ])
        db.add(SkillInstance(skill_id=64, agent_id=4, version_no=2, enabled=True, tenant_id=TENANT))
        db.add(AgentInfo(agent_id=4, version_no=2, tenant_id=TENANT, created_by="owner"))

    baseline = provenance_snapshot(engine)
    bindings = snapshot(engine)
    installed_files = {path: path.read_bytes() for path in root.rglob("*") if path.is_file()}
    report = command("--repair-provenance", expect=1, read_only=True)
    rows = {row["skill_id"]: row for row in report["rows"]}
    assert rows[60]["reason"] == "legacy_skill_not_official"
    assert rows[61]["status"] == "would_verify" and rows[61]["repair_relation"] and rows[61]["tool_id"] == 70
    assert rows[62]["reason"] == "installed_skill_content_mismatch"
    assert rows[63]["reason"] == "duplicate_skill_relation"
    assert rows[64]["reason"] == "existing_agent_version_requires_relation_review"
    assert rows[65]["reason"] == "stored_skill_guide_mismatch"
    assert rows[66]["status"] == "would_verify" and not rows[66]["repair_relation"]
    assert 67 not in rows
    assert "reviewed --skill-id" in command("--repair-provenance", "--apply", "--actor", "reviewer", expect=2)
    assert provenance_snapshot(engine) == baseline

    for key in (60, 62, 63, 64, 65, 67):
        refused, = command("--repair-provenance", "--apply", "--skill-id", str(key), "--actor", "reviewer",
                           expect=1)["rows"]
        assert refused["status"] == "blocked"
    assert provenance_snapshot(engine) == baseline

    with engine.begin() as db:
        db.execute(text("""
            CREATE FUNCTION nexent.reject_fixture_provenance() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN
                RAISE EXCEPTION 'fixture rejects provenance write';
            END;
            $$;
            CREATE TRIGGER reject_fixture_provenance BEFORE UPDATE ON nexent.ag_skill_info_t
              FOR EACH ROW EXECUTE FUNCTION nexent.reject_fixture_provenance();
        """))
    flags = ("--repair-provenance", "--apply", "--skill-id", "61", "--actor", "reviewer")
    failed, = command(*flags, expect=1)["rows"]
    assert failed["reason"] == "database_error"
    assert provenance_snapshot(engine) == baseline
    with engine.begin() as db:
        db.execute(text("DROP TRIGGER reject_fixture_provenance ON nexent.ag_skill_info_t"))
    repaired, = command(*flags)["rows"]
    assert repaired["status"] == "verified" and repaired["sha256"] == rows[61]["sha256"]
    after_skills, after_relations = provenance_snapshot(engine)
    before_skills, before_relations = baseline
    adopted, = [row for row in after_skills if row["skill_id"] == 61]
    assert adopted["skill_name"] == f"{PACKAGE}_1"
    assert adopted["official_package"] == {"name": PACKAGE, "sha256": rows[61]["sha256"]}
    assert adopted["updated_by"] == "reviewer"
    assert [row for row in after_skills if row["skill_id"] != 61] == [row for row in before_skills if row["skill_id"] != 61]
    assert [row for row in after_relations if row["skill_id"] != 61] == before_relations
    assert [row["tool_id"] for row in after_relations if row["skill_id"] == 61] == [70]
    skipped, = command("--repair-provenance", "--apply", "--skill-id", "66", "--actor", "reviewer",
                       expect=1)["rows"]
    assert skipped["reason"] == "official_package_already_claimed"
    repeated, = command(*flags)["rows"]
    assert repeated["status"] == "already_verified"
    assert provenance_snapshot(engine) == (after_skills, after_relations)
    assert snapshot(engine) == bindings
    assert {path: path.read_bytes() for path in root.rglob("*") if path.is_file()} == installed_files


def test_competing_adoptions_leave_one_official_installation(postgres, tmp_path):
    engine, command = postgres
    with Session(engine) as db, db.begin():
        db.add(tool_definition(70, TENANT))
        for key, suffix in ((61, 1), (62, 2)):
            db.add(legacy_definition(tmp_path / "skills", key, f"{PACKAGE}_{suffix}"))

    def adopt(key):
        return command("--repair-provenance", "--apply", "--skill-id", str(key), "--actor", "reviewer",
                       expect=(0, 1))["rows"][0]

    with ThreadPoolExecutor(max_workers=2) as workers:
        outcomes = list(workers.map(adopt, (61, 62)))
    winner, = [row for row in outcomes if row["status"] == "verified"]
    rejected, = [row for row in outcomes if row["status"] == "blocked"]
    assert rejected["reason"] == "official_package_already_claimed"
    before = provenance_snapshot(engine)
    skills, relations = before
    assert [row["skill_id"] for row in skills if row["official_package"]] == [winner["skill_id"]]
    assert [(row["skill_id"], row["tool_id"]) for row in relations] == [(winner["skill_id"], 70)]

    with pytest.raises(AppException, match="already installed"):
        create_skill({"name": f"{PACKAGE}_3", "tool_ids": [70]}, TENANT,
                     official_package={"name": PACKAGE, "sha256": winner["sha256"]})
    assert provenance_snapshot(engine) == before
