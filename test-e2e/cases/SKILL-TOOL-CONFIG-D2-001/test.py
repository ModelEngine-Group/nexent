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
from sqlalchemy.orm import Session, sessionmaker

ROOT = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(ROOT), str(ROOT / "backend"), str(ROOT / "sdk")]

from web.server.exception_handlers import register_exception_handlers
from permission.authorization import agent_debug as agent_debug_access, grant_storage, rbac, tool_access
from permission.authorization.grants import GrantAction, GrantScope, ResourceType
from infrastructure.rdb.resource_grants import ResourceGrant
from infrastructure.rdb.account_record import UserAccount, UserTenant
from infrastructure.rdb import agent_snapshot_records, client as rdb_client
from management.api.agent import configuration as agent_api
from management.api.skill import skill as skill_api
from management.api.tool import configuration as tool_api
from management.db.agent import repository as agent_db
from management.db.identity import group as group_db
from management.db.models import (
    AgentInfo, SkillInfo, SkillInstance, SkillToolRelation, TenantGroupInfo, TenantGroupUser, ToolInfo, ToolInstance,
)
from management.db.skill import repository as skill_db
from management.db.tool import repository as tool_db
from management.services.agent import authorization, configuration as agent_configuration
from permission.resources import denylist as resource_denylist
from management.services.skill import service, shared_tool, transfer
from management.services.tool import discovery

TENANT = "fixture-tenant"
PACKAGE = "search-web-tavily"
MODEL_TABLES = [AgentInfo, ToolInfo, ToolInstance, SkillInfo, SkillInstance, SkillToolRelation, TenantGroupInfo, TenantGroupUser, ResourceGrant, UserTenant, UserAccount]


@pytest.fixture
def app_client(monkeypatch, tmp_path):
    engine = create_engine(os.environ["NEXENT_OFFICIAL_SKILL_TEST_DSN"])
    with engine.begin() as connection:
        # Requiring a new schema prevents this fixture from running against a configured Nexent database.
        connection.execute(text("CREATE SCHEMA nexent"))
    try:
        with engine.begin() as connection:
            for model in MODEL_TABLES:
                model.__table__.create(connection)
            connection.execute(text("ALTER TABLE nexent.ag_skill_instance_t DROP COLUMN uses_shared_tool_config"))
            migration = ROOT / "deploy/sql/migrations/v2.9.2_001_skill_tool_binding.sql"
            connection.exec_driver_sql(migration.read_text(encoding="utf-8"))

        @contextmanager
        def sessions(db_session=None):
            if db_session is None:
                db_session = rdb_client.current_ambient_session()
            if db_session is not None:
                yield db_session
            else:
                with Session(engine) as session, session.begin():
                    yield session

        monkeypatch.setattr(rdb_client.db_client, "session_maker", sessionmaker(bind=engine))
        for module in (rdb_client, agent_debug_access, agent_db, agent_snapshot_records, group_db, service, shared_tool, skill_db, tool_db):
            monkeypatch.setattr(module, "get_db_session", sessions)
        no_policy = lambda *args, **kwargs: None

        def empty_policy(tenant_id, *, session=None):
            return tool_access.ToolDenylist(frozenset(), frozenset())

        for module in (resource_denylist, tool_access):
            monkeypatch.setattr(module, "load_tool_denylist", empty_policy)
        for module in (agent_api, skill_api, tool_api):
            monkeypatch.setattr(module, "get_current_user_id", lambda _: ("editor", TENANT))
            monkeypatch.setattr(module, "record_security_event", no_policy)
        monkeypatch.setattr(authorization, "get_user_role_by_tenant", lambda **_: "DEV")
        monkeypatch.setattr(agent_configuration, "get_user_tenant_by_user_id", lambda _: {"user_role": "DEV"})
        monkeypatch.setattr(rbac, "_ensure_loaded", lambda: None)
        monkeypatch.setattr(rbac, "_points_for", lambda roles, tenant_id=None:
                            frozenset({"agent:edit"}) if "DEV" in roles and tenant_id == TENANT else frozenset())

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
                delete_flag="N",
            )
            session.add_all([
                UserAccount(user_id="editor", user_email="editor@fixture.invalid", user_roles=["DEV"]),
                UserTenant(user_id="editor", tenant_id=TENANT, delete_flag="N"),
                TenantGroupInfo(group_id=7, group_name="Editors", tenant_id=TENANT, delete_flag="N"),
                TenantGroupUser(group_id=7, user_id="editor", delete_flag="N"),
            ])
            tool = ToolInfo(tool_id=70, name="tavily_search", author=TENANT, is_available=True, source="local", params=[
                {"name": "tavily_api_key", "type": "string", "optional": False},
                {"name": "max_results", "type": "integer", "default": 5, "optional": True, "constraints": {"ge": 0, "le": 100}},
                {"name": "image_filter", "type": "boolean", "default": True, "optional": True},
            ])
            session.add_all([draft, tool])
            session.flush()
            grant_storage.replace(
                session, tenant_id=TENANT, resource_type=ResourceType.AGENT,
                resource_id="1", actor_id="owner", scope=GrantScope.GROUPS,
                items=[(7, GrantAction.EDIT)],
            )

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
    assert _ok(client.post("/skills/install", json={"skill_names": [PACKAGE]}))["installed"] == [PACKAGE]
    with sessions() as session:
        official = session.scalars(select(SkillInfo).where(SkillInfo.skill_name == PACKAGE)).one()
        skill_id = official.skill_id
        assert official.source == "official"
    assert (tmp_path / "installed" / PACKAGE / "SKILL.md").is_file()

    zip_content("Refreshed bundled content")
    assert _ok(client.post("/skills/install", json={"skill_names": [PACKAGE]}))["installed"] == [PACKAGE]
    with sessions() as session:
        refreshed = session.get(SkillInfo, skill_id)
        assert refreshed.skill_name == PACKAGE and "Refreshed bundled content" in refreshed.skill_content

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
        assert "Refreshed bundled content" in session.get(SkillInfo, skill_id).skill_content
    assert "Refreshed bundled content" in (tmp_path / "installed" / PACKAGE / "SKILL.md").read_text()

    query = {"skill_id": skill_id, "agent_id": 1}
    skill_request = {**query, "enabled": True}
    tool_request = {"tool_id": 70, "agent_id": 1, "enabled": True}
    instance = _ok(client.get("/skills/instance", params=query))
    assert not instance["enabled"]
    limit = next(field for field in instance["config_schemas"] if field["name"] == "max_results")
    assert limit["constraints"] == {"ge": 0, "le": 100}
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
    _ok(client.post("/skills/instance/update", json={**skill_request, "enabled": False}))
    assert not _ok(client.post("/tool/search", json=tool_request))["enabled"]
    save_tool({"max_results": 3})
    assert _ok(client.post("/tool/search", json=tool_request))["params"]["max_results"] == 3
    _ok(client.post("/tool/update", json={**tool_request, "enabled": False, "params": {}}))


@pytest.mark.case_id("SKILL-TOOL-CONFIG-D2-001")
@pytest.mark.stage("D2")
def test_bulk_skill_selection_auto_binds_and_merges_shared_fields(app_client, monkeypatch):
    client, sessions, _, _ = app_client
    assert _ok(client.post("/skills/install", json={"skill_names": [PACKAGE]}))["installed"] == [PACKAGE]
    with sessions() as session:
        skill_id = session.scalar(select(SkillInfo.skill_id).where(SkillInfo.skill_name == PACKAGE))

    def select_skill(fields):
        return client.post("/agent/update", json={
            "agent_id": 1, "enabled_skill_ids": [skill_id],
            "skill_instances": [{"skill_id": skill_id, "enabled": True, "config_values": fields}],
        })

    def reject_skill_write(*args, **kwargs):
        raise RuntimeError("Injected selection write failure")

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
        skill_id = session.scalar(select(SkillInfo.skill_id).where(SkillInfo.skill_name == PACKAGE))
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


@pytest.mark.case_id("SKILL-TOOL-CONFIG-D2-001")
@pytest.mark.stage("D2")
def test_custom_name_conflict_preserves_contents_and_skips_alias(app_client):
    client, sessions, _, tmp_path = app_client
    with sessions() as session:
        session.add(SkillInfo(skill_name=PACKAGE, tenant_id=TENANT, source="custom", skill_content="Customer copy"))
    response = client.post("/skills/install", json={"skill_names": [PACKAGE]})
    assert response.status_code == 400, response.text
    with sessions() as session:
        skill = session.scalars(select(SkillInfo)).one()
        assert (skill.source, skill.skill_content) == ("custom", "Customer copy")
    assert not (tmp_path / "installed" / PACKAGE).exists()


@pytest.mark.case_id("SKILL-TOOL-CONFIG-D2-001")
@pytest.mark.stage("D2")
def test_old_skill_preserves_values_and_test_uses_only_authorized_draft(app_client, monkeypatch):
    from management.services.tool import validation

    client, sessions, _, _ = app_client
    _ok(client.post("/skills/install", json={"skill_names": [PACKAGE]}))
    with sessions() as session:
        skill_id = session.scalar(select(SkillInfo.skill_id))
        session.add(SkillInstance(agent_id=1, tenant_id=TENANT, skill_id=skill_id, version_no=0, enabled=True,
                                  config_values={"tavily_api_key": "fixture-key", "max_results": 9}))
    query = {"agent_id": 1, "skill_id": skill_id}
    tool = {"agent_id": 1, "tool_id": 70}
    form = _ok(client.get("/skills/instance", params=query))
    assert form["config_values"]["max_results"] == 9 and "fixture-key" not in str(form)
    assert _ok(client.post("/tool/search", json=tool))["configured_fields"] == ["tavily_api_key"]
    with sessions() as session:
        assert session.scalar(select(ToolInstance)) is None

    calls = []

    class Search:
        def __init__(self, **kwargs):
            calls.append(kwargs)

        def forward(self, query):
            return {"query": query}

    monkeypatch.setattr(validation, "_get_tool_class_by_name", lambda name: Search)
    request = {**tool, "name": "tavily_search", "source": "local", "use_saved_config": True,
               "inputs": {"query": "probe"}, "params": {"max_results": 7}}
    assert _ok(client.post("/tool/validate", json=request)) == {"query": "probe"}
    assert calls[-1]["tavily_api_key"] == "fixture-key" and calls[-1]["max_results"] == 7
    _ok(client.post("/agent/update", json={"agent_id": 1, "enabled_skill_ids": [skill_id]}))
    assert _ok(client.post("/tool/search", json=tool))["is_skill_dependency_only"]
    _ok(client.post("/tool/validate", json={**request, "params": {"tavily_api_key": "temporary"}}))
    assert calls[-1]["tavily_api_key"] == "temporary"
    for override in ({"agent_id": 42}, {"tool_id": 71}, {"name": "exa_search"},
                     {"params": {"tavily_api_key": None}}, {"source": "mcp"}):
        response = client.post("/tool/validate", json={**request, **override})
        assert 400 <= response.status_code < 500 and "fixture-key" not in response.text
    assert len(calls) == 2
    with monkeypatch.context() as patch:
        patch.setattr(Search, "forward", lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("fixture-key")))
        failure = client.post("/tool/validate", json=request)
        assert failure.status_code == 500 and "fixture-key" not in failure.text
    with sessions() as session:
        linked = session.scalar(select(ToolInstance))
        assert linked.params == {"tavily_api_key": "fixture-key", "max_results": 9}
    _ok(client.post("/agent/update", json={"agent_id": 1, "enabled_skill_ids": []}))
    assert not _ok(client.post("/tool/search", json=tool))["enabled"]


@pytest.mark.case_id("SKILL-TOOL-CONFIG-D2-001")
@pytest.mark.stage("D2")
def test_failed_bulk_save_rolls_back_and_offline_tools_do_not_block_changes(app_client):
    client, sessions, _, _ = app_client
    _ok(client.post("/skills/install", json={"skill_names": [PACKAGE]}))
    with sessions() as session:
        session.add(ToolInfo(tool_id=71, name="unrelated", author=TENANT, is_available=True, source="local",
                             params=[{"name": "size", "type": "integer", "optional": True}]))
        session.add(ToolInstance(agent_id=1, version_no=0, tenant_id=TENANT, tool_id=70, enabled=True,
                                 params={"tavily_api_key": "fixture-key"}))
    _ok(client.post("/agent/update", json={"agent_id": 1, "name": "rejected", "enabled_tool_ids": [70],
                                            "shared_tool_params": {"70": {"unknown": 1}}}), 400)
    with sessions() as session:
        assert session.scalar(select(AgentInfo.name)) == "example"
        session.scalar(select(ToolInfo).where(ToolInfo.tool_id == 70)).is_available = False
    _ok(client.post("/agent/update", json={"agent_id": 1, "enabled_tool_ids": []}))
    _ok(client.post("/agent/update", json={"agent_id": 1, "enabled_tool_ids": [71], "tool_params": {"71": {"size": 4}}}))
    with sessions() as session:
        old, new = session.scalars(select(ToolInstance).order_by(ToolInstance.tool_id))
        assert not old.enabled and old.params == {"tavily_api_key": "fixture-key"}
        assert new.enabled and new.params == {"size": 4}


@pytest.mark.case_id("SKILL-TOOL-CONFIG-D2-001")
@pytest.mark.stage("D2")
@pytest.mark.parametrize("manual", [False, True])
def test_legacy_image_model_survives_first_save_and_unbinding(app_client, monkeypatch, manual):
    from infrastructure.rdb import model_records

    client, sessions, _, _ = app_client
    monkeypatch.setattr(model_records, "get_model_by_model_id", lambda *args: {"model_type": "vlm"})
    with sessions() as session:
        tool = session.scalar(select(ToolInfo))
        tool.name = "analyze_image"
        tool.params = [{"name": "selected_model_id", "type": "integer", "optional": True}]
        session.add_all([
            SkillInfo(skill_id=50, skill_name="analyze-image", tenant_id=TENANT, source="official"),
            SkillToolRelation(skill_id=50, tool_id=70),
            SkillInstance(agent_id=1, tenant_id=TENANT, version_no=0, skill_id=50, enabled=True,
                          config_values={"selected_model_id": 42}),
        ])
    query = {"agent_id": 1, "skill_id": 50}
    assert _ok(client.get("/skills/instance", params=query))["config_values"] == {"selected_model_id": 42}
    if manual:
        _ok(client.post("/agent/update", json={"agent_id": 1, "enabled_tool_ids": [70]}))
    else:
        _ok(client.post("/agent/update", json={"agent_id": 1, "enabled_skill_ids": [50],
                                                "skill_instances": [{"skill_id": 50, "config_values": {}}]}))
    with sessions() as session:
        linked = session.scalar(select(ToolInstance))
        assert linked.params == {"selected_model_id": 42} and linked.is_skill_dependency_only is not manual
        assert session.scalar(select(SkillInstance.uses_shared_tool_config))
    _ok(client.post("/agent/update", json={"agent_id": 1, "enabled_skill_ids": []}))
    with sessions() as session:
        assert session.scalar(select(ToolInstance.enabled)) is manual


@pytest.mark.case_id("SKILL-TOOL-CONFIG-D2-001")
@pytest.mark.stage("D2")
def test_mixed_tool_batch_rolls_back_both_writes(app_client, monkeypatch):
    from contracts.errors.exceptions import ValidationError
    from management.services.tool import configuration

    client, sessions, _, _ = app_client
    _ok(client.post("/skills/install", json={"skill_names": [PACKAGE]}))
    with sessions() as db:
        db.add(ToolInfo(tool_id=71, name="ordinary", author=TENANT, is_available=True, source="local",
                        params=[{"name": "size", "type": "integer", "optional": True}]))
        for tool_id, params in [(70, {"tavily_api_key": "fixture-key", "max_results": 2}), (71, {"size": 3})]:
            db.add(ToolInstance(agent_id=1, version_no=0, tenant_id=TENANT, tool_id=tool_id, enabled=True,
                                params=params))

    def snapshot():
        with sessions() as db:
            return (db.scalar(select(AgentInfo.name)),
                    [(item.tool_id, item.enabled, item.params) for item in
                     db.scalars(select(ToolInstance).order_by(ToolInstance.tool_id))])

    before = snapshot()
    expected = ("edited", [(70, True, {"tavily_api_key": "fixture-key", "max_results": 7}), (71, True, {"size": 8})])
    request = {"agent_id": 1, "name": "edited", "enabled_tool_ids": [70, 71],
               "shared_tool_params": {"70": {"max_results": 7}}, "tool_params": {"71": {"size": 8}}}
    update = configuration.update_tool_info_impl
    staged = []

    def reject_after_both_writes(*args, **kwargs):
        update(*args, **kwargs)
        staged.append(snapshot())
        raise ValidationError("Controlled late failure")

    with monkeypatch.context() as patch:
        patch.setattr(configuration, "update_tool_info_impl", reject_after_both_writes)
        _ok(client.post("/agent/update", json=request), 400)
    assert staged == [expected]
    assert snapshot() == before
    _ok(client.post("/agent/update", json=request))
    assert snapshot() == expected


@pytest.mark.case_id("SKILL-TOOL-CONFIG-D2-001")
@pytest.mark.stage("D2")
@pytest.mark.parametrize("provider", ["dify", "idata"])
def test_knowledge_options_require_matching_saved_connection(app_client, monkeypatch, provider):
    from management.services.tool import knowledge_options

    client, sessions, _, _ = app_client
    endpoint = "https://kb.invalid"
    connection = {"server_url": endpoint, "api_key": "fixture-only"}
    query = {"agent_id": 1, "tool_id": 70, "provider": f"{provider}_search", "server_url": endpoint}
    denied = [{"agent_id": 2}, {"server_url": "https://other.invalid"}, {"tool_id": 71}]
    if provider == "idata":
        connection["user_id"] = query["provider_user"] = "scope"
        denied.append({"provider_user": "other"})
    with sessions() as db:
        db.get(ToolInfo, 70).name = query["provider"]
        db.add_all([
            SkillInfo(skill_id=50, skill_name=f"search-{provider}", tenant_id=TENANT, source="official"),
            SkillToolRelation(skill_id=50, tool_id=70),
            ToolInstance(agent_id=1, version_no=0, tenant_id=TENANT, tool_id=70, enabled=True, params=connection),
        ])
    calls = []

    def datasets(*args):
        calls.append(args)
        stats = {"base_info": {"doc_count": 2, "chunk_count": 5, "metadata": connection}}
        return {"indices_info": [{"name": "kb", "display_name": "Documents", "stats": stats}]}

    def spaces(*args):
        calls.append(args)
        return [{"id": "space", "name": "Workspace", "metadata": connection}]

    monkeypatch.setattr(knowledge_options, f"fetch_{provider}_datasets_impl", datasets)
    monkeypatch.setattr(knowledge_options, "fetch_idata_knowledge_spaces_impl", spaces)
    path = "/tool/knowledge-options"
    if provider == "idata":
        assert _ok(client.post(path, json={**query, "kind": "spaces"})) == [{"id": "space", "name": "Workspace"}]
        query["knowledge_space_id"] = "space"
    query["kind"] = "datasets"
    assert _ok(client.post(path, json=query)) == [
        {"id": "kb", "name": "Documents", "doc_count": 2, "chunk_count": 5},
    ]
    for change in denied:
        response = client.post(path, json={**query, **change})
        assert response.status_code == 403 and "fixture-only" not in response.text
    base = (endpoint, "fixture-only")
    assert calls == ([(*base, "scope"), (*base, "scope", "space")] if provider == "idata" else [base])
    with sessions() as db:
        assert db.scalar(select(ToolInstance)).params == connection
