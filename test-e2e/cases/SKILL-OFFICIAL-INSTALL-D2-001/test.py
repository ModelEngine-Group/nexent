# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Run the official archive install API against an isolated catalog."""

from contextlib import contextmanager
from copy import deepcopy
from hashlib import sha256
from pathlib import Path
from shutil import copyfile
import sys
from zipfile import ZipFile

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import Column, Integer, MetaData, String, Table, create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool
import yaml

ROOT = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(ROOT), str(ROOT / "backend"), str(ROOT / "sdk")]

from backend.http.server.exception_handlers import register_exception_handlers
from infrastructure.official_skill_packages import OFFICIAL_SINGLE_TOOL_PACKAGES, read_official_declaration
from management.api.skill import skill as api
from management.db.skill import repository
from management.db.models import ToolInfo
from management.services.skill import service, transfer

TENANT = "fixture-tenant"


@pytest.mark.case_id("SKILL-OFFICIAL-INSTALL-D2-001")
@pytest.mark.stage("D2")
@pytest.mark.parametrize("bundled", [None, *sorted(OFFICIAL_SINGLE_TOOL_PACKAGES)])
def test_official_single_tool_install(monkeypatch, tmp_path, bundled):
    package_name = bundled or "search-web-tavily"
    archive = tmp_path / f"{package_name}.zip"
    if bundled:
        directory = ROOT / "deploy/docker/assets/official-skills-zip"
        tool_name = read_official_declaration(directory, package_name)["declared_tool_name"]
        copyfile(directory / archive.name, archive)
    else:
        tool_name = "tavily_search"
        manifest = f"---\nname: {package_name}\ndescription: Fixture\nallowed-tools: [{tool_name}]\n---\nOriginal."
        with ZipFile(archive, "w") as package:
            package.writestr(f"{package_name}/SKILL.md", manifest)
    with ZipFile(archive) as package:
        bundled_files = {Path(entry.filename).relative_to(package_name).as_posix(): package.read(entry)
                         for entry in package.infolist() if not entry.is_dir()}
    installed_path = tmp_path / "installed" / package_name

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
    provenance = {}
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
        provenance.update(kwargs["official_package"])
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
    request = {"skill_names": [package_name]}
    base_tool = dict(name=tool_name, author=TENANT, source="local", delete_flag="N", is_available=1)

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
            assert missing.json()["details"]["tool_name"] == tool_name
            assert installed == {} and provenance == {} and writes == []
            assert not installed_path.exists()

            with engine.begin() as conn:
                conn.execute(tools.insert(), {**base_tool, "tool_id": 5})
            created = client.post("/skills/install", json=request)
            assert created.status_code == 200, created.text
            assert created.json()["installed"] == [package_name]
            assert created.json()["total"] == 1
            assert installed[package_name]["tool_ids"] == [5]
            assert provenance["name"] == package_name
            digest = sha256()
            installed_files = [path for path in sorted(installed_path.rglob("*")) if path.is_file()]
            assert {path.relative_to(installed_path).as_posix() for path in installed_files} == set(bundled_files)
            for path in installed_files:
                file = path.relative_to(installed_path).as_posix()
                contents = bundled_files[file]
                assert path.read_bytes() == contents
                digest.update(file.encode("utf-8") + b"\x00")
                digest.update(sha256(contents).digest())
            assert digest.hexdigest() == provenance["sha256"]
            if bundled:
                assert installed[package_name]["config_schemas"]
                assert installed[package_name]["config_values"]
                configuration = yaml.safe_load(bundled_files["config/config.yaml"])
                assert all(value in (None, "") for field, value in configuration.items()
                           if field == "password" or field.endswith("api_key"))
            original = deepcopy(installed)
            assert writes == ["extract"]

            with engine.begin() as conn:
                conn.execute(tools.insert(), {**base_tool, "tool_id": 6})
            ambiguous = client.post("/skills/install", json=request)
            assert ambiguous.status_code == 400, ambiguous.text
            assert ambiguous.json()["details"]["reason"] == "ambiguous_local_tool"
            assert ambiguous.json()["details"]["tool_name"] == tool_name
            assert installed == original and writes == ["extract"]
            assert provenance["sha256"] == digest.hexdigest()
            assert all((installed_path / file).read_bytes() == contents for file, contents in bundled_files.items())
    finally:
        engine.dispose()
