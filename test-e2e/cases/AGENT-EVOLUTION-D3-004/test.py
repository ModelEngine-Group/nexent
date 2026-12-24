# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""D3. Real approval, publication, skill files, and restore against a disposable PostgreSQL schema."""

import asyncio
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import delete, func, select, update

from contracts.constants import environment
from contracts.errors.codes import ErrorCode
from contracts.errors.exceptions import AppException
from d3.evolution_publication import object_store, read_version, restore_version, schema, validated_candidates
from infrastructure.rdb.account_record import RolePermission, TenantGroupInfo, TenantGroupUser, UserAccount
from infrastructure.rdb.client import get_db_session
from infrastructure.rdb.conversation_record import ConversationRecord
from infrastructure.rdb.resource_versions import ResourceEvent, ResourceVersion, pinned_files
from infrastructure.rdb.skill_execution_records import SkillToolRelation
from jiuwen_context_runtime import context_database, seed_agent
from management.db.evolution.models import EvolutionCandidate
from management.db.models import AgentInfo, AgentVersion, SkillInfo, SkillInstance, ToolInstance
from management.services.evolution import execution, mutations, online_validation, views
from management.services.skill import service
from nexent.skills import SkillManager

CASE_ID = "AGENT-EVOLUTION-D3-004"
pytestmark = [pytest.mark.case_id(CASE_ID), pytest.mark.stage("D3")]
USER, TENANT = "owner", "spike-tenant"
BASE = "Prepare the report"
FIRST = BASE + ". Split by currency"
SECOND = FIRST + ". Deduplicate refunds"
ASSETS = dict(asset_digest="frozen", core="jiuwen", runtime_build="controlled", cases=[])
ORIGINAL = {"schema_version": 4, "mode": "generic_chat",
            "skill_mounts": [{"skill_id": 7, "config_values": {"unit": "cents"}}]}


def _fixture(engine, root):
    schema(engine)
    for table in (RolePermission, TenantGroupInfo, TenantGroupUser, SkillToolRelation, ResourceVersion, ResourceEvent):
        table.__table__.create(engine, checkfirst=True)
    seed_agent(engine)
    with get_db_session() as s:
        s.execute(update(AgentInfo).values(prompt=BASE))
        s.add(UserAccount(user_id=USER, user_email="owner@example.test", user_roles=["USER"]))
        s.add(AgentVersion(agent_id=42, tenant_id=TENANT, version_no=1, created_by=USER, status="RELEASED"))
        s.add(SkillInfo(skill_id=7, tenant_id=TENANT, skill_name="refund", skill_description="audit",
                        skill_content="old", source="custom", created_by=USER))
        for version in (0,1):
            s.add(SkillInstance(skill_instance_id=7, skill_id=7, version_no=version, agent_id=42,
                                tenant_id=TENANT, user_id=USER, enabled=True, created_by=USER))
        s.add(ConversationRecord(conversation_id=61, created_by=USER, agent_id=42, conversation_title="workbench",
                                 workbench_config=ORIGINAL, workbench_config_version=1))
    folder = root / TENANT / "refund"
    folder.mkdir(parents=True)
    (folder / "SKILL.md").write_text("---\nname: refund\ndescription: audit\n---\nold", encoding="utf-8")
    (folder / "example.txt").write_bytes(b"example")


def prompt(text):
    return {"component": "prompt", "field_path": "agent_info.prompt", "before": BASE, "after": text}


def human(item, action, **changes):
    return asyncio.run(mutations.mutate(item[0], action, {**item[1], **changes}, USER, TENANT))


def rejected(call, *args, **changes):
    with pytest.raises(AppException) as exc:
        call(*args, **changes)
    assert exc.value.error_code == ErrorCode.AGENT_EVOLUTION_CONFLICT


def version(no=0):
    return read_version(USER,TENANT,42,no)


def _edit_prompt(text):
    with get_db_session() as s:
        s.execute(update(AgentInfo).where(AgentInfo.version_no == 0).values(prompt=text,updated_by="other-editor"))


def _publish_and_restore(engine):
    from management.services.agent.versions import rollback_version_impl

    def candidates(*, selected=1):
        return validated_candidates(
            USER, TENANT, 42, 1, [[prompt(FIRST)], [prompt(SECOND)], [prompt("wrong")]],
            ASSETS, selected=selected, siblings=selected == 0,
        )

    main_id, (first, second, third) = candidates()
    rejected(human, third, "approve")
    rejected(human, first, "approve")
    main = views.get_task(main_id, USER, TENANT)
    assert main["display_candidate_id"] == main["selected_candidate_id"] == second[0]
    assert main["approved_candidate_id"] is None and not views.get_candidate(first[0], USER, TENANT)["actions"]
    assert human(second, "approve")["status"] == "APPROVED"
    with get_db_session() as s:
        s.add(ToolInstance(tool_instance_id=44,tool_id=92,agent_id=42,tenant_id=TENANT,version_no=0,
                           params={"top_k": 6},created_by="other-editor",enabled=True))
    rejected(human,second,"publish")
    assert version()["tools"][0]["params"] == {"top_k": 6}
    assert version()["current_version_no"] == 1 and not version(1)["tools"]
    with get_db_session() as s:
        s.execute(delete(ToolInstance).where(ToolInstance.tool_instance_id == 44))
    assert human(second,"approve", release_note="verified")["status"] == "APPROVED"
    assert version()["current_version_no"] == 1
    rejected(human,second,"publish",content_digest="edited")
    released = human(second,"publish")["release"]
    assert human(second,"publish")["release"] == released
    with get_db_session() as s:
        assert s.scalar(select(func.count()).select_from(AgentVersion)) == 2
        assert s.scalar(select(AgentVersion.release_note).where(AgentVersion.version_no == 2)) == "verified"
    in_flight = version(2)
    assert in_flight["prompt"] == SECOND and version()["prompt"] == SECOND
    _edit_prompt("unpublished")
    rejected(rollback_version_impl,42,TENANT,1)
    assert version()["prompt"] == "unpublished"
    _edit_prompt(SECOND)
    asyncio.run(restore_version(engine,USER,TENANT,42,1))
    assert version()["prompt"] == BASE and in_flight["prompt"] == SECOND

    task_id, (first, second, third) = candidates(selected=0)
    rejected(human,third,"approve")
    rejected(human,first,"approve",target={**first[1]["target"],"base_version":2})
    human(first,"approve")
    detail = views.get_task(task_id, USER,TENANT)
    assert detail["display_candidate_id"] == detail["selected_candidate_id"] == detail["approved_candidate_id"] == first[0]
    rejected(human,second,"approve")
    rejected(human,second,"publish")
    actual = human(first,"publish")["release"]["agent_version_no"]
    assert version(actual)["prompt"] == FIRST
    assert version(actual)["evolution_source"] == dict(task_id=task_id,candidate_id=first[0])
    asyncio.run(restore_version(engine,USER,TENANT,42,1))
    assert views.get_task(task_id, USER,TENANT)["release"]["agent_version_no"] == actual
    _, (_, incomplete, _) = candidates()
    with get_db_session() as s:
        s.execute(update(EvolutionCandidate).where(EvolutionCandidate.candidate_id==incomplete[0]).values(validation={}))
    rejected(human,incomplete,"approve")


def _skills(engine, root, monkeypatch):
    from management.services.conversation.service import (
        get_conversation_service, update_conversation_workbench_config_service,
    )
    edit = dict(component="skill_content",name="refund",field_path="content",binding_id=7,skill_id=7,
                before="old",after="deduplicate")
    task, [bound] = validated_candidates(USER,TENANT,42,1,[[edit]],ASSETS)
    human(bound,"approve")
    receipt = human(bound,"publish")["release"]
    current = version(receipt["agent_version_no"])["skills"][0]
    # Published Agents pin a private resource version; the shared skill retains its original identity.
    skill, = [item for item in receipt["resource_versions"] if item["kind"] == "skill"]
    assert current["skill_id"] == 7 and current["skill_version_id"] == skill["version_id"]
    assert current["content"] == "deduplicate" and current["description"] == "audit"
    files = pinned_files(TENANT, current)
    assert files["example.txt"] == b"example" and files["SKILL.md"].strip().endswith(b"deduplicate")
    assert (root/TENANT/current["name"]/"example.txt").read_bytes() == b"example"
    assert (root/TENANT/"refund"/"SKILL.md").read_bytes().endswith(b"old")
    _, [temporary] = validated_candidates(USER,TENANT,42,1,[[edit]],ASSETS,
        workbench=dict(conversation_id=61,expected_version=1,skill_id=7))
    with get_db_session() as s:
        rec = s.get(EvolutionCandidate,temporary[0])
        rec.validation = dict(rec.validation,primary_evaluator_id=1,required_evaluator_ids=[],evaluation_set_id=31,
                              target_ids=[1], environment_digest="same")
    monkeypatch.setattr(online_validation,"prepare_validation",AsyncMock(return_value={"request_digest":"same"}))
    human(temporary, "approve")
    mounted = human(temporary, "publish")["release"]
    assert mounted["workbench_version"] == 2
    asyncio.run(restore_version(engine,USER,TENANT,42,1))
    assert version()["skills"][0]["skill_id"] == 7 and version(1)["skills"][0]["content"] == "old"
    assert views.get_task(task,USER,TENANT)["release"] == receipt
    config = get_conversation_service(61,USER,TENANT)["workbench_config"]
    assert config["skill_mounts"] == [dict(skill_id=mounted["skill_id"], config_values={"unit":"cents"})]
    restored = update_conversation_workbench_config_service(61,ORIGINAL,2,USER)
    assert restored["workbench_config"]["skill_mounts"] == ORIGINAL["skill_mounts"]
    assert restored["workbench_config_version"] == 3
    assert version()["current_version_no"] == 1


def test_evolution_publication(monkeypatch, tmp_path):
    monkeypatch.setattr(environment, "CONTAINER_SKILLS_PATH", str(tmp_path))
    monkeypatch.setattr(SkillManager,"_instance",None)
    manager = SkillManager(str(tmp_path))
    monkeypatch.setattr(service,"get_skill_manager",lambda:manager)
    monkeypatch.setattr(execution,"freeze_execution",AsyncMock(return_value=ASSETS))
    with context_database(monkeypatch) as engine, object_store():
        _fixture(engine,tmp_path)
        _publish_and_restore(engine)
        _skills(engine,tmp_path,monkeypatch)
