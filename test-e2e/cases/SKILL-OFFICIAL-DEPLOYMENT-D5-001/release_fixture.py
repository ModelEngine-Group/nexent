# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Run fixture operations inside the Management image under test."""

import hashlib
import json
import os
from pathlib import Path
import sys
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from sqlalchemy import select

from infrastructure.rdb.client import get_db_session
from infrastructure.rdb.skill_execution_records import read_tool_skill_pairs
from infrastructure.system_configuration.runtime import load_system_configuration
from management.db.models import AgentInfo, SkillInfo, SkillInstance, SkillToolRelation, ToolInfo, ToolInstance, UserTenant

TENANT = "upgrade-pilot"
OTHER = "upgrade-neighbor"
PACKAGE = "search-web-tavily"
TOOL = 70001
AGENT = 71001
NEIGHBOR = 71002
GROUP_AGENT = 71003
ACTOR = "fixture-owner"
READER = "fixture-reader"
NON_MEMBER = "fixture-non-member"
OUTSIDE_TENANT = "fixture-outside-tenant"


def seed():
    from management.services.skill.transfer import install_skills_from_zip_for_tenant

    assert install_skills_from_zip_for_tenant([PACKAGE], TENANT, ACTOR) == [PACKAGE]
    assert install_skills_from_zip_for_tenant([PACKAGE], OTHER, ACTOR) == [PACKAGE]

    secret = os.environ["OFFICIAL_REHEARSAL_DUMMY_TOOL_KEY"]
    with get_db_session() as db:
        skills = {
            (skill.tenant_id, skill.skill_name): skill.skill_id
            for skill in db.scalars(select(SkillInfo).where(SkillInfo.tenant_id.in_([TENANT, OTHER])))
        }
        db.add(AgentInfo(agent_id=AGENT, tenant_id=TENANT, version_no=2, created_by=ACTOR))
        db.flush()
        db.add_all([
            ToolInfo(tool_id=TOOL, name="tavily_search", author=TENANT, source="local", is_available=True,
                     params=[{"name": "tavily_api_key", "type": "string", "optional": False},
                             {"name": "max_results", "type": "integer", "optional": True},
                             {"name": "image_filter", "type": "boolean", "optional": True}]),
            AgentInfo(agent_id=AGENT, tenant_id=TENANT, version_no=0, created_by=ACTOR),
            AgentInfo(agent_id=NEIGHBOR, tenant_id=OTHER, version_no=0, created_by=ACTOR),
            SkillInstance(agent_id=AGENT, version_no=0, skill_id=skills[(TENANT, PACKAGE)],
                          tenant_id=TENANT, enabled=True,
                          config_values={"tavily_api_key": secret, "max_results": 2, "image_filter": False}),
            SkillInstance(agent_id=AGENT, version_no=2, skill_id=skills[(TENANT, PACKAGE)],
                          tenant_id=TENANT, enabled=True, config_values={"max_results": 7}),
            SkillInstance(agent_id=NEIGHBOR, version_no=0, skill_id=skills[(OTHER, PACKAGE)],
                          tenant_id=OTHER, enabled=True, config_values={"max_results": 3}),
            ToolInstance(agent_id=AGENT, version_no=2, tool_id=TOOL, tenant_id=TENANT, enabled=True,
                         params={"tavily_api_key": secret, "max_results": 7}),
        ])
    print(json.dumps({"agent_id": AGENT, "skill_id": skills[(TENANT, PACKAGE)], "tool_id": TOOL}))


def seed_publication_accounts(password):
    from infrastructure.rdb.account_record import TenantGroupInfo, TenantGroupUser
    from management.db.identity.account import create_account
    from management.db.identity.user_tenant import insert_user_tenant
    from management.utils.account_passwords import hash_password

    encoded = hash_password(password)
    with get_db_session() as db:
        for user in (ACTOR, READER, NON_MEMBER, OUTSIDE_TENANT):
            email = f"{user}@example.com"
            create_account(email, encoded, user_id=user, db_session=db)
            insert_user_tenant(user, OTHER if user == OUTSIDE_TENANT else TENANT,
                               user_email=email, db_session=db)
        group = TenantGroupInfo(tenant_id=TENANT, group_name="Publication fixture group")
        db.add(group)
        db.flush()
        db.add(TenantGroupUser(group_id=group.group_id, user_id=READER))
        agent = db.get(AgentInfo, (AGENT, 0))
        agent.group_ids = str(group.group_id)
        agent.ingroup_permission = "READ_ONLY"
        db.add(AgentInfo(agent_id=GROUP_AGENT, tenant_id=TENANT, version_no=0, created_by=ACTOR,
                         group_ids=str(group.group_id), ingroup_permission="EDIT"))


def publication():
    from infrastructure.official_skill_packages import OFFICIAL_SINGLE_TOOL_PACKAGES
    from deploy.common.bootstrap.account import bootstrap_super_admin

    password = os.environ["OFFICIAL_REHEARSAL_ACCOUNT_PASSWORD"]
    dummy_key = os.environ["OFFICIAL_REHEARSAL_DUMMY_TOOL_KEY"]
    seed_publication_accounts(password)
    bootstrap_super_admin("fixture-operator@example.com", password)

    def request(path, *, payload=None, token=None, expected=200):
        headers = {"Content-Type": "application/json"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        data = json.dumps(payload).encode() if payload is not None else None
        try:
            response = urlopen(Request(f"http://gateway:5013{path}", data=data, headers=headers), timeout=10)
        except HTTPError as error:
            response = error
        with response:
            status = response.status
            body = response.read().decode()
        if any(value in body for value in (password, dummy_key)):
            raise AssertionError(f"{path} disclosed a fixture credential")
        if status != expected:
            raise AssertionError(f"{path} returned {status}, expected {expected}")
        return json.loads(body)

    def signin(user, *, role="USER"):
        identity = request("/api/user/signin", payload={"email": f"{user}@example.com", "password": password})
        account = identity["data"]["user"]
        assert role in account["roles"]
        if role != "SU":
            assert account["id"] == user
        return identity["data"]["session"]["access_token"]

    def publish(agent_id, token, expected=200):
        return request(f"/api/agent/{agent_id}/publish", payload={"version_name": "Credential-safe snapshot"},
                       token=token, expected=expected)

    def edit(agent_id, token, max_results, expected=200):
        return request("/api/tool/update", payload={
            "agent_id": agent_id, "tool_id": TOOL, "enabled": True, "params": {"max_results": max_results},
        }, token=token, expected=expected)

    operator = signin("fixture-operator", role="SU")
    tenant = request("/api/tenants", payload={
        "tenant_name": "Official package tenant fixture", "skill_names": sorted(OFFICIAL_SINGLE_TOOL_PACKAGES),
    }, token=operator, expected=201)["data"]
    installed = tenant["installed_skill_names"]
    assert set(installed) == OFFICIAL_SINGLE_TOOL_PACKAGES
    with get_db_session() as db:
        tenant_id = tenant["tenant_id"]
        assert db.scalar(select(UserTenant.user_id).where(UserTenant.tenant_id == tenant_id)) is None
        bindings = db.execute(
            select(SkillInfo.skill_name, ToolInfo.name)
            .join(SkillToolRelation, SkillToolRelation.skill_id == SkillInfo.skill_id)
            .join(ToolInfo, ToolInfo.tool_id == SkillToolRelation.tool_id)
            .where(SkillInfo.tenant_id == tenant_id, SkillInfo.source == "official", ToolInfo.author == tenant_id,
                   ToolInfo.source == "local", ToolInfo.is_available.is_(True))
        ).all()
        assert len(bindings) == len(installed)
        assert {package for package, _ in bindings} == OFFICIAL_SINGLE_TOOL_PACKAGES

    owner, reader, non_member, outside = (signin(user) for user in (ACTOR, READER, NON_MEMBER, OUTSIDE_TENANT))
    publish(AGENT, None, 401)
    for agent_id, token, status, code in (
        (AGENT, reader, 403, "agent_read_only"),
        (AGENT, outside, 404, "agent_not_found"),
        (GROUP_AGENT, non_member, 403, "agent_read_only"),
    ):
        assert publish(agent_id, token, status)["message"]["code"] == code
        assert edit(agent_id, token, 25, status)["message"]["code"] == code
    with get_db_session() as db:
        assert db.get(AgentInfo, (AGENT, 0)).current_version_no is None
        assert db.get(AgentInfo, (GROUP_AGENT, 0)).current_version_no is None
        (tool,), = db.execute(select(ToolInstance).where(
            ToolInstance.agent_id == AGENT, ToolInstance.version_no == 0, ToolInstance.tenant_id == TENANT,
        ))
        assert tool.params["max_results"] == 2

    group_version = publish(GROUP_AGENT, reader)["version_no"]
    edited = edit(AGENT, owner, 9)
    assert edited["config_source"] == "tool"
    assert edited["tool_instance"]["params"] == {"max_results": 9, "image_filter": False}
    assert "tavily_api_key" in edited["configured_fields"]
    version = publish(AGENT, owner)["version_no"]
    assert edit(AGENT, owner, 11)["tool_instance"]["params"]["max_results"] == 11
    print(json.dumps({"version": version, "group_version": group_version}))


def refresh():
    from management.services.skill.transfer import install_skills_from_zip_for_tenant

    assert install_skills_from_zip_for_tenant([PACKAGE], TENANT, ACTOR) == [PACKAGE]
    with get_db_session() as db:
        skill_id = db.scalar(select(SkillInfo.skill_id).where(
            SkillInfo.tenant_id == TENANT, SkillInfo.skill_name == PACKAGE,
        ))
    print(json.dumps({"skill_id": skill_id}))


def read():
    (instance, binding), = read_tool_skill_pairs(AGENT, 0, TENANT)
    values = instance["config_values"]
    with get_db_session() as db:
        tools = list(db.scalars(select(ToolInstance).where(
            ToolInstance.agent_id == AGENT, ToolInstance.tenant_id == TENANT, ToolInstance.version_no == 0,
        )))
        assert len(tools) <= 1
        tool_values = {key: value for key, value in tools[0].params.items() if key != "tavily_api_key"} if tools else {}
        has_tool_key = bool(tools and tools[0].params.get("tavily_api_key"))
    root = Path(os.environ["SKILLS_PATH"]) / TENANT / PACKAGE
    print(json.dumps({
        "values": {key: value for key, value in values.items() if key != "tavily_api_key"},
        "legacy_contains_key": "tavily_api_key" in values,
        "tool_ids": binding["tool_ids"],
        "tool_values": tool_values,
        "has_tool_key": has_tool_key,
        "files": {path.relative_to(root).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
                  for path in sorted(root.rglob("*")) if path.is_file()},
    }))


if __name__ == "__main__":
    load_system_configuration()
    {"seed": seed, "refresh": refresh, "publish": publication, "read": read}[sys.argv[1]]()
