# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Exercise the browser's local Skill delete route through Gateway and Management."""

import time

from fastapi import FastAPI
import httpx
import jwt
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from gateway.application import create_gateway_app
from gateway.utils.configuration import GatewaySettings
from infrastructure.rdb.client import db_client
from infrastructure.rdb.skill_execution_records import SkillInfo, SkillInstance, SkillRepository
from management.api.skill import repository
from management.services.skill import files, permission, service
from shared.postgres import postgres_url

pytestmark = [pytest.mark.case_id("RESOURCE-CENTER-MANAGE-D2-002"), pytest.mark.stage("D2")]


@pytest.mark.asyncio
async def test_local_skill_delete(monkeypatch, migrated_postgres, tmp_path):
    tenant, owner = "delete-tenant", "delete-owner"
    key = "local-skill-delete-fixture-signing-key"
    now = int(time.time())
    token = jwt.encode({"sub": owner, "ver": 1, "iss": "nexent", "aud": "authenticated",
                        "iat": now - 1, "exp": now + 300}, key, algorithm="HS256")

    async def principal(query):
        assert query["kind"] == "session" and query["user_id"] == owner
        return {"kind": "session", "user_id": owner, "tenant_id": tenant, "role": "DEV"}

    management = FastAPI()
    management.include_router(repository.skill_repository_router, prefix="/api")
    monkeypatch.setattr(repository, "get_current_user_id", lambda _: (owner, tenant))
    monkeypatch.setattr(repository, "ensure_skill_repository_access", lambda _: None)
    monkeypatch.setattr(permission, "get_user_role_by_tenant", lambda **_: "DEV")
    monkeypatch.setattr(files, "CONTAINER_SKILLS_PATH", str(tmp_path))
    monkeypatch.setattr(service.SkillService, "_local_skills_dir", lambda *_: str(tmp_path))
    monkeypatch.setattr(service, "get_skill_manager", object)
    edge = create_gateway_app(
        authentication=True, settings=GatewaySettings(jwt_secret=key, signing_secret=key),
        identity_lookup=principal, transport=httpx.ASGITransport(app=management),
    )
    engine = create_engine(postgres_url(database=migrated_postgres.database))
    sessions = sessionmaker(bind=engine)
    monkeypatch.setattr(db_client, "session_maker", sessions)
    try:
        with sessions.begin() as db:
            skills = [SkillInfo(skill_name=name, tenant_id=tenant, created_by=owner, source="custom")
                      for name in ("unlisted", "listed", "referenced")]
            db.add_all(skills)
            db.flush()
            unlisted, listed, referenced = [skill.skill_id for skill in skills]
            snapshot = SkillRepository(skill_id=listed, publisher_tenant_id=tenant, publisher_user_id=owner,
                                       name="listed", status="shared", skill_info_json={}, skill_zip_base64="YQ==")
            db.add(snapshot)
            db.add(SkillInstance(skill_id=referenced, tenant_id=tenant, agent_id=987, version_no=0))
            db.flush()
            listing_id = snapshot.skill_repository_id

        path = "/api/repository/skill/local/"
        async with edge.router.lifespan_context(edge), httpx.AsyncClient(
            transport=httpx.ASGITransport(app=edge), base_url="http://test",
        ) as client:
            assert (await client.delete(f"{path}{unlisted}")).status_code == 401
            client.headers["Authorization"] = f"Bearer {token}"
            blocked = await client.delete(f"{path}{referenced}")
            assert blocked.status_code == 400 and "referenced" in blocked.json()["detail"]
            for skill_id in (unlisted, listed):
                response = await client.delete(f"{path}{skill_id}")
                assert response.status_code == 200, response.text
                assert response.json() == {"success": True}

        with sessions() as db:
            assert [db.get(SkillInfo, sid).delete_flag for sid in (unlisted, listed, referenced)] == ["Y", "Y", "N"]
            saved = db.get(SkillRepository, listing_id)
            assert (saved.status, saved.delete_flag, saved.skill_zip_base64) == ("shared", "N", "YQ==")
    finally:
        engine.dispose()
