# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Exercise trusted installation and shared configuration against PostgreSQL."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import os
from pathlib import Path
import sys
from zipfile import ZipFile

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import Session

ROOT = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(ROOT), str(ROOT / "backend"), str(ROOT / "sdk")]

from backend.http.server.exception_handlers import register_exception_handlers
from contracts.constants import environment
from infrastructure import agent_debug_access
from infrastructure.rdb import account_access, agent_snapshot_records
from management.api.agent import agent as agent_api
from management.api.skill import skill as skill_api
from management.api.tool import tool_config as tool_api
from management.db.agent import repository as agent_db
from management.db.identity import group as group_db
from management.db.models import (
    AgentInfo, SkillInfo, SkillInstance, SkillToolRelation, TenantGroupInfo, TenantGroupUser, ToolInfo, ToolInstance,
)
from management.db.skill import repository as skill_db
from management.db.tool import repository as tool_db
from management.services.agent import authorization
from management.services.configuration import resource_denylist
from management.services.skill import service, shared_tool, transfer
from management.services.tool import discovery

TENANT = "fixture-tenant"
PACKAGE = "search-web-tavily"
MODEL_TABLES = [AgentInfo, ToolInfo, ToolInstance, SkillInfo, SkillInstance, SkillToolRelation, TenantGroupInfo, TenantGroupUser]


@pytest.fixture
def app_client(monkeypatch, tmp_path):
    monkeypatch.setattr(environment, "OFFICIAL_SKILL_SHARED_WRITE_SCOPE", f"{TENANT}/{PACKAGE}")
    engine = create_engine(os.environ["NEXENT_OFFICIAL_SKILL_TEST_DSN"])
    with engine.begin() as connection:
        # Requiring a new schema prevents this fixture from running against a configured Nexent database.
        connection.execute(text("CREATE SCHEMA nexent"))
    try:
        with engine.begin() as connection:
            for model in MODEL_TABLES:
                model.__table__.create(connection)
            connection.execute(text("ALTER TABLE nexent.ag_skill_info_t DROP COLUMN official_package"))
            connection.execute(text("ALTER TABLE nexent.ag_skill_instance_t DROP COLUMN uses_shared_tool_config"))
            migration = ROOT / "deploy/sql/migrations/v2.9.1_001_official_skill_package.sql"
            connection.exec_driver_sql(migration.read_text(encoding="utf-8"))

        @contextmanager
        def sessions(db_session=None):
            if db_session is not None:
                yield db_session
            else:
                with Session(engine) as session, session.begin():
                    yield session

        for module in (agent_db, agent_snapshot_records, group_db, service, shared_tool, skill_db, tool_db):
            monkeypatch.setattr(module, "get_db_session", sessions)
        no_policy = lambda *args, **kwargs: None
        for module in (resource_denylist, shared_tool):
            monkeypatch.setattr(module, "require_skill_allowed", no_policy)
            monkeypatch.setattr(module, "require_tool_allowed", no_policy)
        for module in (agent_api, skill_api, tool_api):
            monkeypatch.setattr(module, "get_current_user_id", lambda _: ("editor", TENANT))
            monkeypatch.setattr(module, "record_security_event", no_policy)
        monkeypatch.setattr(authorization, "get_user_role_by_tenant", lambda **_: "DEV")
        monkeypatch.setattr(
            agent_debug_access, "query_group_ids_by_user_in_tenant",
            lambda user_id, tenant_id: account_access.query_group_ids_by_user_in_tenant(
                user_id, tenant_id, session_factory=sessions,
            ),
        )
        monkeypatch.setattr(resource_denylist, "load_tool_denylist", lambda *_: resource_denylist.ToolDenylist(
            frozenset(), frozenset(),
        ))
        monkeypatch.setattr(service, "get_config_snapshot", lambda: {"MAX_SKILL_UPLOAD_SIZE_MB": 1, "MAX_SKILLS_PER_TENANT": 30})
        monkeypatch.setattr(skill_db, "get_config_snapshot", service.get_config_snapshot)
        monkeypatch.setattr(service.SkillService, "_local_skills_dir", lambda *args: str(tmp_path / "installed"))
        monkeypatch.setattr(service.SkillService, "_resolve_local_skills_dir_for_overlay", lambda *args: None)
        monkeypatch.setattr(service.SkillService, "list_visible_skills", lambda self, **kw: skill_db.list_skills(TENANT))
        monkeypatch.setattr(transfer, "OFFICIAL_SKILLS_ZIP_PATH", str(tmp_path))

        def zip_content(body):
            with ZipFile(tmp_path / f"{PACKAGE}.zip", "w") as archive:
                archive.writestr(f"{PACKAGE}/SKILL.md",
                    f"---\nname: {PACKAGE}\ndescription: Fixture\nallowed-tools: [tavily_search]\n---\n{body}")
        zip_content("Original bundled content")
        with sessions() as session:
            draft = AgentInfo(
                agent_id=1, version_no=0, tenant_id=TENANT, name="example", created_by="owner",
                ingroup_permission="EDIT", group_ids="7", delete_flag="N",
            )
            session.add_all([
                TenantGroupInfo(group_id=7, group_name="Editors", tenant_id=TENANT, delete_flag="N"),
                TenantGroupUser(group_id=7, user_id="editor", delete_flag="N"),
            ])
            tool = ToolInfo(tool_id=70, name="tavily_search", author=TENANT, is_available=True, source="local", params=[
                {"name": "tavily_api_key", "type": "string", "optional": False},
                {"name": "max_results", "type": "integer", "default": 5, "optional": True},
                {"name": "image_filter", "type": "boolean", "default": True, "optional": True},
            ])
            custom = SkillInfo(skill_name=PACKAGE, tenant_id=TENANT, source="official", skill_content="Legacy unverified")
            session.add_all([draft, tool, custom])

        app = FastAPI()
        register_exception_handlers(app)
        app.include_router(agent_api.agent_config_router)
        app.include_router(skill_api.router)
        app.include_router(tool_api.router)
        monkeypatch.setattr(tool_api, "search_tool_info_impl", discovery.search_tool_info_impl)
        with TestClient(app) as client:
            yield client, sessions, zip_content, tmp_path
    finally:
        with engine.begin() as connection:
            connection.execute(text("DROP SCHEMA nexent CASCADE"))
        engine.dispose()


def _ok(response, status=200):
    assert response.status_code == status, response.text
    return response.json()


@pytest.mark.case_id("SKILL-TOOL-CONFIG-D2-001")
@pytest.mark.stage("D2")
def test_trusted_skill_and_tool_share_a_transactional_binding(app_client, monkeypatch):
    client, sessions, zip_content, tmp_path = app_client
    assert _ok(client.post("/skills/install", json={"skill_names": [PACKAGE]}))["installed"] == [f"{PACKAGE}_1"]
    with sessions() as session:
        legacy = session.scalar(select(SkillInfo).where(SkillInfo.skill_name == PACKAGE))
        official = session.scalar(select(SkillInfo).where(SkillInfo.skill_name == f"{PACKAGE}_1"))
        assert legacy.official_package is None and legacy.skill_content == "Legacy unverified"
        skill_id = official.skill_id
        old_digest = official.official_package["sha256"]
        assert official.official_package["name"] == PACKAGE and len(old_digest) == 64
    assert f'name: "{PACKAGE}_1"' in (tmp_path / "installed" / f"{PACKAGE}_1" / "SKILL.md").read_text()

    zip_content("Refreshed bundled content")
    assert _ok(client.post("/skills/install", json={"skill_names": [PACKAGE]}))["installed"] == [f"{PACKAGE}_1"]
    with sessions() as session:
        refreshed_digest = session.get(SkillInfo, skill_id).official_package["sha256"]
        assert refreshed_digest != old_digest

    @contextmanager
    def fail_commit():
        with sessions() as session:
            yield session
            raise RuntimeError("Injected official installation commit failure")

    zip_content("Replacement that must not survive")
    with monkeypatch.context() as context:
        context.setattr(service, "get_db_session", fail_commit)
        _ok(client.post("/skills/install", json={"skill_names": [PACKAGE]}), 500)
    with sessions() as session:
        assert session.get(SkillInfo, skill_id).official_package["sha256"] == refreshed_digest
    assert "Refreshed bundled content" in (tmp_path / "installed" / f"{PACKAGE}_1" / "SKILL.md").read_text()

    query = {"skill_id": skill_id, "agent_id": 1}
    skill_request = {**query, "enabled": True}
    tool_request = {"tool_id": 70, "agent_id": 1, "enabled": True}
    assert not _ok(client.get("/skills/instance", params=query))["enabled"]
    _ok(client.post("/skills/instance/update", json=skill_request), 400)

    def fail_skill_write(*args, **kwargs):
        raise RuntimeError("Injected second write failure")

    with monkeypatch.context() as context:
        context.setattr(shared_tool, "create_or_update_skill_by_skill_info", fail_skill_write)
        _ok(client.post("/skills/instance/update", json={
            **skill_request, "config_values": {"tavily_api_key": "fixture-key"},
        }), 500)
    with sessions() as session:
        assert session.scalars(select(SkillInstance)).all() == []
        assert session.scalars(select(ToolInstance)).all() == []

    def save_skill(fields):
        return _ok(client.post("/skills/instance/update", json={**skill_request, "config_values": fields}))["instance"]

    def save_tool(fields):
        return _ok(client.post("/tool/update", json={**tool_request, "params": fields}))

    bound = save_skill({"tavily_api_key": "fixture-key", "max_results": 0})
    assert bound["config_values"]["max_results"] == 0 and bound["configured_fields"] == ["tavily_api_key"]
    assert "fixture-key" not in str(bound)
    with monkeypatch.context() as rollout:
        rollout.setattr(environment, "OFFICIAL_SKILL_SHARED_WRITE_SCOPE", "another-tenant/*")
        blocked_skill = _ok(client.post("/skills/instance/update", json={
            **skill_request, "config_values": {"max_results": 4},
        }), 400)
        blocked_tool = _ok(client.post("/tool/update", json={
            **tool_request, "params": {"max_results": 4},
        }), 400)
        assert blocked_skill["message"]["code"] == blocked_tool["message"]["code"] == "official_skill_rollout_disabled"
        assert _ok(client.get("/skills/instance", params=query))["config_values"]["max_results"] == 0
    with ThreadPoolExecutor(2) as workers:
        jobs = (workers.submit(save_tool, {"image_filter": False}), workers.submit(save_skill, {"max_results": 9}))
        for job in jobs:
            job.result()
    assert _ok(client.get("/skills/instance", params=query))["config_values"] == {"image_filter": False, "max_results": 9}
    tool_read = _ok(client.post("/tool/search", json=tool_request))
    assert tool_read["params"] == {"image_filter": False, "max_results": 9}
    assert tool_read["configured_fields"] == ["tavily_api_key"]
    save_tool({"max_results": None})
    assert _ok(client.get("/skills/instance", params=query))["config_values"]["max_results"] == 5
    _ok(client.post("/tool/update", json={**tool_request, "enabled": False, "params": {}}))
    _, protected = shared_tool.apply_bulk_shared_bindings(1, TENANT, "editor", None, None, [])
    assert protected == {70}
    with sessions() as session:
        shared_tool.validate_publication(session, TENANT, 1, [
            {"enabled": True, "uses_shared_tool_config": True, "skill_id": skill_id},
        ])
        skill = session.scalars(select(SkillInstance)).one()
        tool = session.scalars(select(ToolInstance)).one()
        assert skill.uses_shared_tool_config and skill.config_values is None
        assert tool.enabled and tool.is_skill_dependency_only
        assert tool.params == {"tavily_api_key": "fixture-key", "image_filter": False}
    with monkeypatch.context() as rollout:
        rollout.setattr(environment, "OFFICIAL_SKILL_SHARED_WRITE_SCOPE", "")
        _ok(client.post("/skills/instance/update", json={**skill_request, "enabled": False}))
        assert not _ok(client.post("/tool/search", json=tool_request))["enabled"]
        save_tool({"max_results": 3})
        assert _ok(client.post("/tool/search", json=tool_request))["params"]["max_results"] == 3
        _ok(client.post("/tool/update", json={**tool_request, "enabled": False, "params": {}}))


@pytest.mark.case_id("SKILL-TOOL-CONFIG-D2-001")
@pytest.mark.stage("D2")
def test_bulk_skill_selection_auto_binds_and_merges_shared_fields(app_client, monkeypatch):
    client, sessions, _, _ = app_client
    assert _ok(client.post("/skills/install", json={"skill_names": [PACKAGE]}))["installed"] == [f"{PACKAGE}_1"]
    with sessions() as session:
        skill_id = session.scalar(select(SkillInfo.skill_id).where(SkillInfo.skill_name == f"{PACKAGE}_1"))

    def select_skill(fields):
        return client.post("/agent/update", json={
            "agent_id": 1, "enabled_skill_ids": [skill_id],
            "skill_instances": [{"skill_id": skill_id, "enabled": True, "config_values": fields}],
        })

    def reject_skill_write(*args, **kwargs):
        raise RuntimeError("Injected selection write failure")

    with monkeypatch.context() as rollout:
        rollout.setattr(environment, "OFFICIAL_SKILL_SHARED_WRITE_SCOPE", f"{TENANT}/search-web-exa")
        result = _ok(select_skill({"tavily_api_key": "fixture-selection-key"}), 400)
        assert result["message"]["code"] == "official_skill_rollout_disabled"
        with sessions() as session:
            assert session.scalars(select(SkillInstance)).all() == []
            assert session.scalars(select(ToolInstance)).all() == []
    _ok(select_skill({}), 400)
    with monkeypatch.context() as context:
        context.setattr(shared_tool, "create_or_update_skill_by_skill_info", reject_skill_write)
        _ok(select_skill({"tavily_api_key": "fixture-selection-key", "max_results": 0}), 500)
    with sessions() as session:
        assert session.scalars(select(SkillInstance)).all() == []
        assert session.scalars(select(ToolInstance)).all() == []

    _ok(select_skill({"tavily_api_key": "fixture-selection-key", "max_results": 0}))
    tool_request = {"tool_id": 70, "agent_id": 1, "enabled": True}
    _ok(client.post("/tool/update", json={**tool_request, "params": {"max_results": 7}}))
    _ok(select_skill({"image_filter": False}))
    _ok(select_skill({}))
    skill = _ok(client.get("/skills/instance", params={"agent_id": 1, "skill_id": skill_id}))
    tool = _ok(client.post("/tool/search", json=tool_request))
    assert skill["config_values"] == tool["params"] == {"max_results": 7, "image_filter": False}
    assert skill["configured_fields"] == tool["configured_fields"] == ["tavily_api_key"]
    with sessions() as session:
        skill_instance = session.scalars(select(SkillInstance)).one()
        tool_instance = session.scalars(select(ToolInstance)).one()
        assert skill_instance.enabled and skill_instance.uses_shared_tool_config
        assert skill_instance.config_values is None
        assert tool_instance.enabled and tool_instance.params["tavily_api_key"] == "fixture-selection-key"


@pytest.mark.case_id("SKILL-TOOL-CONFIG-D2-001")
@pytest.mark.stage("D2")
@pytest.mark.parametrize("skill_first", [True, False], ids=["skill_first", "tool_first"])
def test_manual_tool_selection_and_skill_share_fields_in_either_order(app_client, skill_first):
    client, sessions, _, _ = app_client
    _ok(client.post("/skills/install", json={"skill_names": [PACKAGE]}))
    with sessions() as session:
        skill_id = session.scalar(select(SkillInfo.skill_id).where(SkillInfo.skill_name == f"{PACKAGE}_1"))
    identity = {"agent_id": 1, "skill_id": skill_id}
    tool_identity = {"agent_id": 1, "tool_id": 70}

    def set_skill(fields, enabled=True):
        return _ok(client.post("/skills/instance/update", json={
            **identity, "enabled": enabled, "config_values": fields,
        }))

    def set_tool(fields, enabled=True):
        return _ok(client.post("/agent/update", json={
            "agent_id": 1, "enabled_tool_ids": [70] if enabled else [],
            "shared_tool_params": {"70": fields} if enabled else {},
        }))

    def read_tool():
        return _ok(client.post("/tool/search", json=tool_identity))

    def read_skill():
        return _ok(client.get("/skills/instance", params=identity))

    if skill_first:
        set_skill({"tavily_api_key": "fixture-shared", "max_results": 4})
        first = read_tool()
        assert first["enabled"] and first["is_skill_dependency_only"]
        assert first["params"]["max_results"] == 4
        set_tool({"max_results": 6})
        assert read_skill()["config_values"]["max_results"] == 6
    else:
        set_tool({"tavily_api_key": "fixture-shared", "max_results": 6})
        previews = read_skill()
        assert not previews["enabled"] and previews["config_values"]["max_results"] == 6
        assert previews["configured_fields"] == ["tavily_api_key"]
        set_skill({"max_results": 9})
        assert read_tool()["params"]["max_results"] == 9

    assert not read_tool()["is_skill_dependency_only"]
    set_skill({"max_results": 7})
    assert read_tool()["params"]["max_results"] == 7
    set_tool({}, enabled=False)
    remaining = read_tool()
    assert remaining["enabled"] and remaining["is_skill_dependency_only"]
    assert remaining["params"]["max_results"] == 7 and remaining["configured_fields"] == ["tavily_api_key"]

    set_tool({})
    set_skill({}, enabled=False)
    assert read_tool()["enabled"] and not read_tool()["is_skill_dependency_only"]
    set_tool({}, enabled=False)
    assert not read_tool()["enabled"]
    with sessions() as session:
        tool = session.scalars(select(ToolInstance)).one()
        assert tool.params["max_results"] == 7 and tool.params["tavily_api_key"] == "fixture-shared"


@pytest.mark.case_id("SKILL-TOOL-CONFIG-D2-001")
@pytest.mark.stage("D2")
def test_bulk_save_rechecks_revoked_membership(app_client):
    client, sessions, _, _ = app_client
    _ok(client.post("/skills/install", json={"skill_names": [PACKAGE]}))

    def save(name, params):
        return client.post("/agent/update", json={
            "agent_id": 1, "name": name, "enabled_tool_ids": [70], "shared_tool_params": {"70": params},
        })

    def persisted_rows():
        with sessions() as session:
            return tuple(session.execute(select(model.__table__)).one() for model in (AgentInfo, ToolInstance))

    _ok(save("allowed", {"tavily_api_key": "fixture-key", "max_results": 4}))
    before = persisted_rows()
    assert before[0].name == "allowed" and before[1].params["max_results"] == 4
    with sessions() as session:
        session.scalars(select(TenantGroupUser).where(TenantGroupUser.user_id == "editor")).one().delete_flag = "Y"

    _ok(save("revoked", {"max_results": 9}), 403)
    assert persisted_rows() == before
