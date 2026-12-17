# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

from pathlib import Path
from unittest.mock import AsyncMock, Mock

import pytest

from contracts.errors.exceptions import ValidationError
from infrastructure.agent_preparation_tools import merge_runtime_tool_records
from infrastructure.nl2agent_binding_facts import verified_binding_facts, verified_binding_refs
from infrastructure.nl2agent_catalog import recommendation_catalogs
from infrastructure.nl2agent_resource_flow import ResourceSources, _authorized_batch_result, _candidate, _candidate_is_bound, coverage_rows
from infrastructure.nl2agent_semantic_retrieval import resource_revision
from infrastructure.redis.nl2agent_state import ResourceStateError
from infrastructure.official_email_skill import email_binding_changes, email_runtime_description, project_email_configuration
from infrastructure.official_skill_packages import declared_official_tools, read_official_declaration


GET_EMAIL = {"tool_id": 11, "name": "get_email", "params": [
    {"name": "imap_server", "type": "string", "default": "fixture"},
    {"name": "imap_port", "type": "integer", "default": 1143},
    {"name": "username", "type": "string", "default": "fixture-user"},
    {"name": "password", "type": "string", "default": "fixture-password"},
]}
SEND_EMAIL = {"tool_id": 12, "name": "send_email", "params": [
    {"name": "smtp_server", "type": "string", "default": "fixture"},
    {"name": "username", "type": "string", "default": "fixture-user"},
    {"name": "password", "type": "string", "default": "fixture-password"},
]}


def test_official_email_archive_declares_exactly_two_distinct_dependencies():
    archive = Path(__file__).resolve().parents[3] / "deploy/docker/assets/official-skills-zip"
    assert read_official_declaration(archive, "email-utils")["declared_tool_names"] == ["get_email", "send_email"]
    assert not declared_official_tools({"name": "email-utils", "allowed_tools": ["get_email", "get_email"]}, "email-utils")


def test_email_projection_redacts_both_passwords_and_groups_same_named_fields():
    schemas, values, configured = project_email_configuration(
        [(GET_EMAIL, {"username": "reader"}), (SEND_EMAIL, {"username": "writer"})], {11},
    )
    assert values["email_receive_enabled"] is True
    assert values["email_send_enabled"] is False
    assert values["email_receive__username"] == "reader"
    assert values["email_send__username"] == "writer"
    assert configured == ["email_receive__password", "email_send__password"]
    assert not any(name in values for name in configured)
    assert next(field for field in schemas if field["name"] == "email_send__username")["depends_on"] == "email_send_enabled"
    assert email_binding_changes([GET_EMAIL, SEND_EMAIL], {11}, {
        "email_send_enabled": True, "email_send__username": "new-writer",
    }) == {11: {}, 12: {"username": "new-writer"}}


@pytest.mark.parametrize("submitted", [
    {},
    {"email_receive_enabled": "true"},
    {"email_receive_enabled": True, "email_send__username": "writer"},
    {"email_send_enabled": True},
])
def test_email_binding_rejects_unselected_and_unavailable_operations(submitted):
    with pytest.raises(ValidationError):
        email_binding_changes([GET_EMAIL], set(), submitted)


@pytest.mark.parametrize("query, default_names, remaining", [
    ("查收最近收到的邮件", ["get_email"], {"tool:12", "tool:99"}),
    ("发送邮件通知", ["send_email"], {"tool:11", "tool:99"}),
    ("收信并回复邮件", ["get_email", "send_email"], {"tool:99"}),
])
def test_creator_deduplicates_only_email_operations_requested(query, default_names, remaining):
    skill = {"candidate_ref": "skill:2", "source": "INSTALLED_SKILL",
             "email_tool_refs": {"get_email": "tool:11", "send_email": "tool:12"}}
    tools = [{"candidate_ref": f"tool:{tool_id}"} for tool_id in (11, 12, 99)]
    row = {"query": query, "installed": [*tools, skill], "installable": [],
           "accepted": [tool["candidate_ref"] for tool in tools]}
    coverage, = coverage_rows({"requirements": {"r1": row}})
    email, *others = coverage["covered_resources"]
    assert email["candidate_ref"] == "skill:2"
    assert email["email_operations"] == default_names
    assert {item["candidate_ref"] for item in others} == remaining
    assert _candidate_is_bound(email, {"skill:2", "skill:2:get_email"}) == (default_names == ["get_email"])


def test_email_runtime_only_uses_explicitly_selected_tool_instance():
    read = {**GET_EMAIL, "source": "local", "is_available": True, "author": "tenant"}
    record = {"selected_tool_ids": [11], "uses_shared_tool_config": True}
    pairs = [(record, {"tool_ids": [11, 12], "tenant_id": "tenant", "name": "email-utils"})]
    definitions = Mock()
    assert merge_runtime_tool_records([read], pairs, definitions) == [read]
    definitions.assert_not_called()
    with pytest.raises(ValidationError, match="requires an enabled shared Tool"):
        merge_runtime_tool_records([], pairs, definitions)
    with pytest.raises(ValidationError, match="requires an enabled shared Tool"):
        merge_runtime_tool_records([read], [({**record, "selected_tool_ids": [99]}, pairs[0][1])], definitions)
    description = email_runtime_description({"get_email", "read_skill_md"}, "zh")
    assert "get_email" in description
    assert "send_email" not in description
    assert "read_skill_md" not in description


def test_email_binding_facts_report_only_the_configured_selected_operation():
    catalog = [
        {"candidate_ref": "tool:11", "name": "get_email", "description": "Read mail", "config": [],
         "inputs": {"days": "integer", "password": "string"}},
        {"candidate_ref": "skill:2", "name": "email-utils", "description": "Read and send mail",
         "email_tool_refs": {"get_email": "tool:11", "send_email": "tool:12"}},
    ]
    tools = [{"tool_id": 11, "params": {field["name"]: field["default"] for field in GET_EMAIL["params"]}}]
    skills = [{"skill_id": 2, "selected_tool_ids": [11], "uses_shared_tool_config": True}]

    facts = verified_binding_facts(catalog, tools, skills)
    assert verified_binding_refs(facts) == {"skill:2", "skill:2:get_email"}
    assert facts[0]["email_operations"] == {
        "get_email": [{"name": "days", "type": "integer", "required": False}],
    }


@pytest.mark.asyncio
async def test_email_recommendation_evidence_survives_reauthorization():
    tenant = "fixture-tenant"
    tool = {"candidate_ref": "tool:11", "resource_type": "tool", "source": "LOCAL_TOOL",
            "name": "get_email", "description": "Read inbox", "installed": True,
            "interfaces": ["imap_server"]}
    skill = {"candidate_ref": "skill:2", "resource_type": "skill", "source": "INSTALLED_SKILL",
             "name": "email-utils", "description": "Email via IMAP and SMTP", "installed": True,
             "email_tool_refs": {"get_email": "tool:11"}}
    raw = [tool, skill]
    authorized, _ = recommendation_catalogs(raw, [])
    row = {
        "query": "查收邮件",
        "installed": [_candidate(item, 0.9) for item in authorized],
        "installable": [],
        "resource_revisions": {item["candidate_ref"]: resource_revision(item) for item in authorized},
    }
    scope = Mock(tenant_id=tenant)
    sources = ResourceSources(AsyncMock(return_value=raw), AsyncMock(return_value=[]), AsyncMock(), AsyncMock())
    state = {"requirements": {"r1": row}, "batch": {"id": "batch1", "requirements": ["r1"]}}
    result = await _authorized_batch_result(scope, state, sources=sources)
    assert len(result["requirements"][0]["installed_candidates"]) == 2

    row["accepted"] = ["skill:2", "tool:11"]
    state["batch"] = None
    result = await _authorized_batch_result(scope, state, sources=sources)
    assert result["requirements"][0]["covered_resources"][0]["email_operations"] == ["get_email"]

    sources.installed.return_value = [
        {**tool, "candidate_ref": "tool:13"}, {**skill, "email_tool_refs": {"get_email": "tool:13"}},
    ]
    with pytest.raises(ResourceStateError, match="resource_evidence_changed"):
        await _authorized_batch_result(scope, state, sources=sources)


@pytest.mark.asyncio
@pytest.mark.parametrize("operations,selected,ready", [
    (["get_email"], [11], True),
    (["send_email"], [11], False),
    (["get_email", "send_email"], [11], False),
    (["get_email", "send_email"], [11, 12], True),
    (["get_email"], [12], False),
])
async def test_recommendation_requires_each_requested_email_operation(operations, selected, ready):
    from contracts.nl2agent_resource_tools import ResourceCandidate
    from infrastructure.nl2agent_resource_recommendation import recommend_installed_resources
    from infrastructure.official_email_skill import EMAIL_OPERATIONS

    ref = "skill:2"
    base = dict(candidate_ref=ref, resource_type="skill", source="INSTALLED_SKILL",
                name="email-utils", description="mail")
    record = dict(base, config=[], email_tool_refs={"get_email": "tool:11", "send_email": "tool:12"})
    facts = {}
    instances = [
        {"tool_id": tool_id, "params": {key: "ok" for key in EMAIL_OPERATIONS[name][3]}}
        for tool_id, name in [(11, "get_email"), (12, "send_email")]
    ]
    candidate = ResourceCandidate(**base, score=.9, requirement_ids=["r1"], email_operations=operations)
    result = await recommend_installed_resources(
        catalog=[record], candidates=[candidate], recommended_refs=[ref], bound_instances=instances,
        bound_skill_params={ref: {}}, load_knowledge=None, draft_description=None, binding_facts=facts,
        shared_bound_skill_refs={ref}, selected_skill_tools={ref: selected},
    )
    assert result.resources[0].is_bound is ready
    assert facts[ref] == {"is_bound": ready, "readiness": "ready" if ready else "not_ready"}
