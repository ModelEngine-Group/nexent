# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Run the official archive install API against an isolated catalog."""

from contextlib import contextmanager
from copy import deepcopy
from pathlib import Path
import sys
from zipfile import ZipFile

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import Column, Integer, MetaData, String, Table, create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

ROOT = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(ROOT), str(ROOT / "backend"), str(ROOT / "sdk")]

from backend.http.server.exception_handlers import register_exception_handlers
from management.api.skill import skill as api
from management.db.skill import repository
from management.db.models import ToolInfo
from management.services.skill import service, transfer

PACKAGE = "search-web-tavily"
TOOL = "tavily_search"
TENANT = "fixture-tenant"


@pytest.mark.case_id("SKILL-OFFICIAL-INSTALL-D2-001")
@pytest.mark.stage("D2")
def test_official_single_tool_install(monkeypatch, tmp_path):
    archive = tmp_path / f"{PACKAGE}.zip"
    manifest = f"---\nname: {PACKAGE}\ndescription: Fixture\nallowed-tools: [{TOOL}]\n---\nOriginal."
    with ZipFile(archive, "w") as package:
        package.writestr(f"{PACKAGE}/SKILL.md", manifest)

    engine = create_engine(
        "sqlite://",
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
        execution_options={"schema_translate_map": {ToolInfo.__table__.schema: None}},
    )
    tools = Table(
        ToolInfo.__tablename__, MetaData(),
        Column("tool_id", Integer, primary_key=True),
        Column("name", String),
        Column("author", String),
        Column("source", String),
        Column("delete_flag", String),
        Column("is_available", Integer),
    )
    installed = {}
    writes = []

    @contextmanager
    def sessions():
        with Session(engine) as session:
            yield session

    def read_skill(name, tenant):
        assert tenant == TENANT
        return deepcopy(installed.get(name))

    def save_skill(data, tenant, **kwargs):
        assert tenant == TENANT
        installed[data["name"]] = deepcopy(data)
        return deepcopy(data)

    monkeypatch.setattr(repository, "get_db_session", sessions)
    monkeypatch.setattr(repository, "get_skill_by_name", read_skill)
    monkeypatch.setattr(repository, "find_official_install", lambda tenant, name: name if name in installed else None)
    monkeypatch.setattr(service, "get_db_session", sessions)
    monkeypatch.setattr(service.SkillService, "_local_skills_dir", lambda *args: str(tmp_path / "installed"))
    monkeypatch.setattr(repository, "create_skill", save_skill)
    monkeypatch.setattr(repository, "update_skill", lambda *args, **kwargs: pytest.fail("Rejected refresh updated Skill"))
    monkeypatch.setattr(transfer, "OFFICIAL_SKILLS_ZIP_PATH", str(tmp_path))
    monkeypatch.setattr(service, "get_config_snapshot", lambda: {"MAX_SKILL_UPLOAD_SIZE_MB": 1})
    monkeypatch.setattr(service.SkillService, "_resolve_local_skills_dir_for_overlay", lambda self: None)
    monkeypatch.setattr(service.SkillService, "_enrich_configs_from_yaml", lambda self, row: row)
    monkeypatch.setattr(service.SkillService, "_delete_local_skill_files", lambda *args, **kwargs: writes.append("delete"))
    extract = service.SkillService._upload_zip_files

    def track_extract(self, *args, **kwargs):
        writes.append("extract")
        return extract(self, *args, **kwargs)

    monkeypatch.setattr(service.SkillService, "_upload_zip_files", track_extract)

    class Files:
        def save_skill(self, data, *, tenant_id):
            assert tenant_id == TENANT
            writes.append("manifest")

    monkeypatch.setattr(service, "get_skill_manager", Files)
    monkeypatch.setattr(api, "get_current_user_id", lambda header: ("fixture-user", TENANT))
    monkeypatch.setattr(api, "record_security_event", lambda *args, **kwargs: None)
    app = FastAPI()
    register_exception_handlers(app)
    app.include_router(api.router)
    request = {"skill_names": [PACKAGE]}
    base_tool = dict(name=TOOL, author=TENANT, source="local", delete_flag="N", is_available=1)

    try:
        tools.create(engine)
        with engine.begin() as conn:
            conn.execute(tools.insert(), [
                {**base_tool, "author": "different-tenant", "tool_id": 1},
                {**base_tool, "source": "mcp", "tool_id": 2},
                {**base_tool, "delete_flag": "Y", "tool_id": 3},
                {**base_tool, "is_available": 0, "tool_id": 4},
            ])

        with TestClient(app) as client:
            missing = client.post("/skills/install", json=request)
            assert missing.status_code == 400, missing.text
            assert missing.json()["details"]["reason"] == "missing_local_tool"
            assert missing.json()["details"]["tool_name"] == TOOL
            assert installed == {} and writes == []

            with engine.begin() as conn:
                conn.execute(tools.insert(), {**base_tool, "tool_id": 5})
            created = client.post("/skills/install", json=request)
            assert created.status_code == 200, created.text
            assert created.json()["installed"] == [PACKAGE]
            assert created.json()["total"] == 1
            assert installed[PACKAGE]["tool_ids"] == [5]
            original = deepcopy(installed)
            assert writes == ["extract"]

            with engine.begin() as conn:
                conn.execute(tools.insert(), {**base_tool, "tool_id": 6})
            ambiguous = client.post("/skills/install", json=request)
            assert ambiguous.status_code == 400, ambiguous.text
            assert ambiguous.json()["details"]["reason"] == "ambiguous_local_tool"
            assert ambiguous.json()["details"]["tool_name"] == TOOL
            assert installed == original and writes == ["extract"]
    finally:
        engine.dispose()
