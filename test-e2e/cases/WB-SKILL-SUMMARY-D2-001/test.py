# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Self-contained loopback HTTP proof for the real Skill router and service."""

from copy import deepcopy
from pathlib import Path
import socket
import sys
import threading
import time

import httpx
import pytest
import uvicorn
from fastapi import FastAPI, HTTPException

REPO = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(REPO / "backend"), str(REPO / "sdk")]

from management.api.skill import skill as skill_api
from permission.authorization.tool_access import ToolDenylist
from permission.resources import denylist as resource_denylist
from management.services.skill import local_config
from management.services.skill import service as skill_service


@pytest.mark.case_id("WB-SKILL-SUMMARY-D2-001")
@pytest.mark.stage("D2")
def test_skill_mount_summary_http_contract(monkeypatch, tmp_path):
    rows = [dict(
        skill_id=index, name="search-web-exa" if index == 1 else "hidden-skill",
        source="local", description="Summary",
        tenant_id="tenant-a", created_by="viewer" if index == 1 else "other",
        group_ids=[], ingroup_permission="PRIVATE", tags=["fixture"],
        config_schemas=[{"name": "exa_api_key", "required": True, "type": "string"}],
        config_values={"max_results": 5}, content="instructions " * 10000, tool_ids=[9],
    ) for index in (1, 2)]
    calls = {"full": 0, "mount": 0, "tools": 0}

    def authorize(value):
        if value != "Bearer fixture-session":
            raise HTTPException(status_code=401, detail="Unauthorized")
        return "viewer", "tenant-a"

    def full_list(tenant_id, *, include_tool_ids=True, include_content=True):
        assert tenant_id == "tenant-a"
        calls["full"] += 1
        excluded = set()
        if not include_tool_ids:
            excluded.add("tool_ids")
        if not include_content:
            excluded.add("content")
        return [{key: deepcopy(value) for key, value in row.items() if key not in excluded} for row in rows]

    def tool_relations(skill_ids):
        assert skill_ids == [1], "Only visible skills may load tool associations"
        calls["tools"] += 1
        return {1: [9]}

    def mount_list(tenant_id):
        assert tenant_id == "tenant-a"
        calls["mount"] += 1
        return [{key: deepcopy(value) for key, value in row.items() if key not in {"content", "tool_ids"}} for row in rows]

    def load_policy(tenant_id):
        assert tenant_id == "tenant-a"
        return ToolDenylist(frozenset(), frozenset({"skill:1"}))

    monkeypatch.setattr(skill_api, "get_current_user_id", authorize)
    monkeypatch.setattr(skill_api, "resource_read_tenant", lambda request, shared: None)
    monkeypatch.setattr(skill_service.skill_db, "list_skills", full_list)
    monkeypatch.setattr(skill_service.skill_db, "get_tool_ids_by_skill_ids", tool_relations)
    monkeypatch.setattr(skill_service.skill_db, "list_skill_mount_summaries", mount_list)
    from contextlib import nullcontext
    from infrastructure import skill_access

    def role(*, user_id, tenant_id):
        assert (user_id, tenant_id) == ("viewer", "tenant-a")
        return "USER"

    def grants(session, *, tenant_id, resource_type, resource_ids):
        assert tenant_id == "tenant-a" and resource_ids == ["2"]
        return {}

    monkeypatch.setattr(skill_service, "get_user_role_by_tenant", role)
    monkeypatch.setattr(skill_access, "get_db_session", lambda session: nullcontext(session))
    monkeypatch.setattr(skill_access.grant_storage, "list_for_resources", grants)
    monkeypatch.setattr(skill_service, "get_skill_manager", lambda: object())
    monkeypatch.setattr(skill_service.SkillService, "_resolve_local_skills_dir_for_overlay", lambda self: str(tmp_path))
    monkeypatch.setattr(local_config, "CONTAINER_SKILLS_PATH", str(tmp_path))
    monkeypatch.setattr(resource_denylist, "load_tool_denylist", load_policy)

    app = FastAPI()
    app.include_router(skill_api.router)
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen(16)
    port = listener.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
    worker = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
    worker.start()
    try:
        deadline = time.monotonic() + 10
        while not server.started and worker.is_alive() and time.monotonic() < deadline:
            time.sleep(0.01)
        assert server.started
        with httpx.Client(base_url=f"http://127.0.0.1:{port}", timeout=10, trust_env=False) as client:
            headers = {"Authorization": "Bearer fixture-session"}
            default = client.get("/skills", headers=headers)
            full = client.get("/skills", params={"include_content": "true"}, headers=headers)
            summary = client.get("/skills", params={"view": "mount"}, headers=headers)
            summary_with_content = client.get(
                "/skills", params={"view": "mount", "include_content": "true"}, headers=headers
            )
            assert default.status_code == full.status_code == summary.status_code == summary_with_content.status_code == 200
            assert calls == {"full": 2, "mount": 2, "tools": 2}
            full_rows, mount_rows = full.json()["skills"], summary.json()["skills"]
            assert default.json()["skills"] == [{key: value for key, value in row.items() if key != "content"} for row in full_rows]
            assert summary_with_content.json()["skills"] == mount_rows
            assert [row["skill_id"] for row in mount_rows] == [1]
            assert mount_rows == [
                {**{key: value for key, value in row.items() if key not in {"content", "tool_ids"}},
                 "blocked_by_denylist": True}
                for row in full_rows
            ]
            assert mount_rows[0]["config_schemas"] == [{"name": "exa_api_key", "required": True, "type": "string"}]
            assert mount_rows[0]["config_values"] == {"max_results": 5}
            assert mount_rows[0]["permission"] == "EDIT"
            assert len(summary.content) < len(full.content) / 10
            assert client.get("/skills", params={"view": "mount"}).status_code == 401
            assert client.get("/skills", params={"view": "invalid"}, headers=headers).status_code == 422
            rows.clear()
            empty = client.get("/skills", params={"view": "mount"}, headers=headers)
            assert empty.status_code == 200 and empty.json() == {"skills": []}
    finally:
        server.should_exit = True
        worker.join(timeout=10)
        listener.close()
        assert not worker.is_alive(), "Owned HTTP server must stop"
