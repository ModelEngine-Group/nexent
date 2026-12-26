# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Business contracts across real Agent list projection and availability helpers."""

from copy import deepcopy
from datetime import datetime, timedelta

import pytest

from contracts.agent.requests import AgentUnavailableReason as Reason
from management.services.agent import catalog as management, read, versions
from permission.authorization.grants import GrantAction
from test.common.agent_grants import AgentGrants


def agent(number, **overrides):
    value = {
        "agent_id": number, "tenant_id": "a", "name": f"agent{number}", "display_name": f"Agent {number}",
        "description": "description", "enabled": True, "model_ids": [1], "group_ids": "7",
        "created_by": "owner", "create_time": datetime(2026, 1, 1) + timedelta(days=number),
        "current_version_no": 1, "ingroup_permission": "READ_ONLY",
    }
    value.update(overrides)
    return value


@pytest.fixture
def sources(mocker):
    agents = [
        agent(1, name="duplicate", display_name="Duplicate", model_ids=[1, 2], current_version_no=99),
        agent(2, name="duplicate", display_name="Duplicate"),
        agent(3, ingroup_permission="PRIVATE"),
        agent(4, enabled=False), agent(5, agent_origin="SYSTEM"), agent(6, group_ids="8"),
    ]
    for module in [management, versions]:
        mocker.patch.object(module, "query_all_agent_info_by_tenant_id", side_effect=lambda **kw: deepcopy(agents))
        mocker.patch.object(module, "enrich_cas_usernames")
    # The reader may edit Agents 1 and 2 and view Agent 3; Agent 6 carries no grant,
    # whatever the legacy group columns of the rows claim.
    grants = AgentGrants(mocker)
    grants.grant(1, GrantAction.EDIT)
    grants.grant(2, GrantAction.EDIT)
    grants.grant(3, GrantAction.VIEW)
    mocker.patch.object(management, "get_server_agent_ids", return_value={1})
    mocker.patch.object(management.TagManagementDB, "list_resource_assignment_display_values_by_ids", return_value={})
    mocker.patch.object(management, "query_version_labels", return_value={1: "Release three", 2: "Release one"})
    metadata = {a["agent_id"]: [{"version_no": 3, "version_name": "Release three"},
                               {"version_no": 1, "version_name": "Release one"}] for a in agents}
    batch_versions = mocker.patch.object(versions, "query_version_lists", return_value=metadata)
    batch_snapshots = mocker.patch.object(versions, "query_agent_snapshots", side_effect=lambda selected, tenant: {
        aid: (deepcopy(next(a for a in agents if a["agent_id"] == aid)), [], []) for aid in selected
    })
    mocker.patch.object(versions, "project_authorized_resource_tags", side_effect=lambda rows, **kw: [
        {**row, "tags": []} for row in rows
    ])
    batch_tools = mocker.patch.object(read, "query_agent_tools_for_list", return_value=([], {}))
    models = {
        1: {"model_id": 1, "tenant_id": "a", "delete_flag": "N", "model_type": "llm", "display_name": "LLM"},
        2: {"model_id": 2, "tenant_id": "a", "delete_flag": "Y", "model_type": "llm"},
    }
    batch_models = mocker.patch.object(read, "get_model_records_by_ids", side_effect=lambda ids: {
        mid: models[mid] for mid in ids if mid in models
    })
    return agents, batch_versions, batch_snapshots, batch_tools, batch_models, grants


@pytest.mark.parametrize(
    "role,expected_ids,expected_permissions",
    [("ADMIN", [1, 2, 3, 6], ["EDIT"] * 4), ("USER", [1, 2, 3], ["EDIT", "EDIT", "READ_ONLY"])],
)
def test_draft_list_visibility_deletion_duplicates_and_metadata(
    mocker, sources, role, expected_ids, expected_permissions,
):
    mocker.patch.object(management, "get_user_tenant_by_user_id", return_value={"user_role": role})
    result = management._list_all_agent_info_sync("a", "reader")
    assert [row["agent_id"] for row in result] == expected_ids
    assert [row["permission"] for row in result] == expected_permissions
    assert result[0]["model_ids"] == [1]
    assert result[0]["model_names"] == ["LLM"]
    assert result[0]["is_a2a_server"] is True
    assert result[0]["is_available"] is True
    assert result[0]["unavailable_reasons"] == []
    assert result[1]["unavailable_reasons"] == [Reason.DUPLICATE_NAME, Reason.DUPLICATE_DISPLAY_NAME]
    assert all("version_label" not in row for row in result)
    assert all(row["tags"] == [] for row in result)
    sources[3].assert_called_once_with(expected_ids, "a")
    sources[4].assert_called_once()


def test_draft_list_reports_deletion_when_all_models_are_deleted(mocker, sources):
    sources[0][0]["model_ids"] = [2]
    mocker.patch.object(management, "get_user_tenant_by_user_id", return_value={"user_role": "ADMIN"})

    result = management._list_all_agent_info_sync("a", "reader")

    assert result[0]["model_ids"] == []
    assert result[0]["is_available"] is False
    assert result[0]["unavailable_reasons"] == [Reason.MODEL_NOT_CONFIGURED, Reason.MODEL_DELETED]


def test_draft_list_preserves_unavailable_tool_when_another_model_survives(mocker, sources):
    instances = [{"agent_id": 1, "tool_id": 3, "params": {"selected_model_id": 2}}]
    definitions = {
        3: {
            "params": [{"name": "selected_model_id", "default": 1}],
            "delete_flag": "N",
            "is_available": True,
        },
    }
    sources[3].return_value = instances, definitions
    mocker.patch.object(management, "get_user_tenant_by_user_id", return_value={"user_role": "ADMIN"})

    result = management._list_all_agent_info_sync("a", "reader")

    assert result[0]["model_ids"] == [1]
    assert result[0]["is_available"] is False
    assert result[0]["unavailable_reasons"] == [Reason.TOOL_UNAVAILABLE]


def test_opt_in_label_changes_only_optional_metadata(mocker, sources):
    mocker.patch.object(management, "get_user_tenant_by_user_id", return_value={"user_role": "ADMIN"})
    original = management._list_all_agent_info_sync("a", "reader")
    labeled = management._list_all_agent_info_sync("a", "reader", include_version_label=True)
    assert labeled[0]["version_label"] == "Release three"
    assert [{k: v for k, v in row.items() if k != "version_label"} for row in labeled] == original


@pytest.mark.parametrize("role,expected_ids", [("ADMIN", [1, 2, 3, 6]), ("USER", [1, 2, 3])])
def test_published_list_preserves_fallback_and_grant_based_visibility(mocker, sources, role, expected_ids):
    """The published list shows the same granted Agents as the draft list."""
    from management.services.knowledge_base import scope

    mocker.patch.object(versions, "get_user_tenant_by_user_id", return_value={"user_role": role})
    knowledge_sources = mocker.patch.object(
        scope, "get_published_knowledge_sources",
        side_effect=lambda selected, _: {
            agent_id: {"local": agent_id == 1, "aidp": False} for agent_id in selected
        },
    )
    result = versions._list_published_agents_sync("a", "reader")
    assert [row["agent_id"] for row in result] == expected_ids
    assert [row["knowledge_sources"] for row in result] == [
        {"local": agent_id == 1, "aidp": False} for agent_id in expected_ids
    ]
    knowledge_sources.assert_called_once_with({aid: 3 if aid == 1 else 1 for aid in expected_ids}, "a")
    assert result[0]["current_version_no"] == 3
    assert result[0]["version_name"] == "Release three"
    assert result[0]["model_ids"] == [1]
    assert result[0]["is_available"] is True
    assert result[0]["unavailable_reasons"] == []
    assert result[1]["unavailable_reasons"] == [Reason.DUPLICATE_NAME, Reason.DUPLICATE_DISPLAY_NAME]
    sources[1].assert_called_once_with(expected_ids, "a")
    sources[2].assert_called_once_with({aid: 3 if aid == 1 else 1 for aid in expected_ids}, "a")
    sources[3].assert_called_once_with(expected_ids, "a")
    sources[4].assert_called_once()


def test_collaborator_candidates_keep_eligible_child_agents_and_skip_knowledge(mocker, sources):
    agents, _, full_snapshots, _, _, _ = sources
    agents[0]["is_main_agent"] = False
    agents[2]["model_ids"] = [2]
    mocker.patch.object(versions, "get_user_tenant_by_user_id", return_value={"user_role": "USER"})
    draft_candidates = mocker.patch.object(
        versions, "query_published_discovery_candidates", return_value=deepcopy(agents),
    )
    knowledge = mocker.patch.object(versions, "_published_knowledge_sources")
    snapshots = mocker.patch.object(
        versions,
        "query_published_discovery_snapshots",
        side_effect=lambda selected, tenant, **kwargs: {
            row["agent_id"]: deepcopy(row) for row in agents if row["agent_id"] in selected
        },
    )
    assert versions._list_collaborator_candidates_sync(["a"], "reader") == [{
        "agent_id": 1, "name": "duplicate", "display_name": "Duplicate", "description": "description",
        "current_version_no": 3, "version_name": "Release three", "tags": [],
    }]
    snapshots.assert_called_once_with({1: 3, 2: 1, 3: 1}, "a", include_search_fields=True)
    draft_candidates.assert_called_once_with("a")
    full_snapshots.assert_not_called()
    knowledge.assert_not_called()


@pytest.mark.asyncio
async def test_collaborator_candidates_use_managed_read(mocker):
    candidates = [{"agent_id": 7, "tags": ["team"]}]
    managed_read = mocker.patch("management.utils.managed_read.run_management_read", return_value=candidates)

    assert await versions.list_collaborator_candidates(["a", "b"], "reader") == candidates
    managed_read.assert_awaited_once_with(
        "agent-collaborator-candidates", versions._list_collaborator_candidates_sync, ["a", "b"], "reader",
    )


def test_collaborator_candidates_skip_tags_when_none_are_available(mocker):
    entry = {"unavailable_reasons": [Reason.MODEL_DELETED]}
    mocker.patch.object(versions, "_collect_published_agents", return_value=([entry], {}, {}))
    project_tags = mocker.patch.object(versions, "project_authorized_resource_tags")

    assert versions._list_collaborator_candidates_sync(["a"], "reader") == []
    project_tags.assert_not_called()


def test_collaborator_candidates_preserve_version_when_tags_fail(mocker):
    raw = agent(7, name=None, description=None, version_name="Release one")
    entry = {"raw_agent": raw, "unavailable_reasons": []}
    mocker.patch.object(versions, "_collect_published_agents", return_value=([entry], {}, {}))
    project_tags = mocker.patch.object(
        versions, "project_authorized_resource_tags", side_effect=RuntimeError("tags unavailable"),
    )

    expected = {
        "agent_id": 7, "name": "Agent 7", "display_name": "Agent 7", "description": "",
        "current_version_no": 1, "version_name": "Release one",
    }
    assert versions._list_collaborator_candidates_sync(["a"], "reader") == [{**expected, "tags": []}]
    project_tags.assert_called_once_with(
        [expected], resource_type="agent", id_field="agent_id", default_tenant_id="a",
    )


def test_list_errors_remain_visible_and_preserve_service_mapping(mocker, sources):
    mocker.patch.object(management, "get_user_tenant_by_user_id", side_effect=RuntimeError("database down"))
    with pytest.raises(ValueError, match="Failed to query all agent info: database down"):
        management._list_all_agent_info_sync("a", "reader")


@pytest.fixture
def discovery_catalog(mocker, sources):
    mocker.patch.object(versions, "get_user_tenant_by_user_id", return_value={"user_role": "USER"})
    mocker.patch.object(versions, "query_published_discovery_candidates", side_effect=lambda tenant: deepcopy(sources[0]))
    mocker.patch.object(versions, "query_published_discovery_snapshots", side_effect=lambda selected, tenant, **kwargs: {
        agent_id: deepcopy(next(row for row in sources[0] if row["agent_id"] == agent_id))
        for agent_id in selected
    })
    return mocker.patch.object(versions, "query_published_discovery_cards", side_effect=lambda keys: {
        (tenant_id, agent_id): {"agent_id": agent_id, "tenant_id": tenant_id, "name": f"agent{agent_id}"}
        for tenant_id, agent_id, _ in keys
    })


def test_published_discovery_pages_only_eligible_cards(mocker, discovery_catalog):
    recent = mocker.patch.object(versions, "list_recent_conversation_agent_ids", return_value=[6, 3, 2, 1])
    knowledge_sources = mocker.patch.object(versions, "_published_knowledge_sources")

    page = versions._list_published_discovery_page_sync(["a"], "reader", "recent", "", 2, 1, [1])

    assert page["total"] == 2
    assert [row["agent_id"] for row in page["items"]] == [3]
    discovery_catalog.assert_called_once_with([("a", 3, 1)])
    versions.project_authorized_resource_tags.assert_called_once()
    assert [row["agent_id"] for row in versions.project_authorized_resource_tags.call_args.args[0]] == [3]
    recent.assert_called_once_with("reader")
    knowledge_sources.assert_not_called()


async def test_discovery_search_excludes_duplicates_and_sub_agents_before_enrichment(
    mocker, sources, discovery_catalog,
):
    sources[0][1]["description"] = "Department finance duplicate"
    sources[0][2]["author"] = "Finance owner"
    # Agent 6 is granted but configured as a sub-agent, so discovery leaves it out.
    sources[5].grant(6)
    sources[0][5].update(is_main_agent=False, description="Finance assistant")
    tag_projection = mocker.patch.object(
        versions, "project_authorized_resource_tags", side_effect=RuntimeError("tags unavailable"),
    )
    page = await versions.list_published_discovery_page(["a"], "reader", "all", " Finance ", 1, 12, [])

    assert page == {
        "items": [{"agent_id": 3, "name": "agent3", "display_name": "agent3", "tags": []}],
        "total": 1,
    }
    discovery_catalog.assert_called_once_with([("a", 3, 1)])
    tag_projection.assert_called_once()


@pytest.mark.parametrize("tab", ["favorites", "recent"])
def test_discovery_with_no_saved_ids_does_not_read_the_catalog(mocker, tab):
    recent = mocker.patch.object(versions, "list_recent_conversation_agent_ids", return_value=[])
    candidates = mocker.patch.object(versions, "query_published_discovery_candidates")

    assert versions._list_published_discovery_page_sync(["a"], "reader", tab, "", 1, 12, []) == {
        "items": [], "total": 0,
    }
    candidates.assert_not_called()
    if tab == "recent":
        recent.assert_called_once_with("reader")
    else:
        recent.assert_not_called()


def test_discovery_favorites_keep_pagination_totals_after_the_last_page(discovery_catalog):
    page = versions._list_published_discovery_page_sync(["a"], "reader", "favorites", "", 2, 1, [3, 6])

    assert page == {"items": [], "total": 1}
    discovery_catalog.assert_called_once_with([])


@pytest.mark.parametrize("scopes_found", [("a",), ("assets",), ()])
async def test_chat_published_lookup_is_targeted_and_prefers_the_callers_tenant(mocker, scopes_found):
    fetch_one = mocker.patch.object(versions, "_list_published_agents_sync", side_effect=lambda tenant, _, agent_id: (
        [{"agent_id": agent_id, "name": tenant}] if tenant in scopes_found else []
    ))
    agent = await versions.get_published_agent_for_chat(["a", "assets"], "reader", 3)

    assert agent == ({"agent_id": 3, "name": scopes_found[0]} if scopes_found else None)
    checked = ["a"] if scopes_found == ("a",) else ["a", "assets"]
    assert [call.args for call in fetch_one.call_args_list] == [(tenant, "reader", 3) for tenant in checked]


@pytest.mark.parametrize("invalid_dependencies", [False, True], ids=["configured", "invalid-dependencies"])
async def test_chat_published_lookup_checks_visibility_and_resolves_only_the_target(mocker, sources, invalid_dependencies):
    from management.services.knowledge_base import scope

    agents, batch_versions, batch_snapshots, *_ = sources
    mocker.patch.object(versions, "get_user_tenant_by_user_id", return_value={"user_role": "USER"})
    resolve_sources = mocker.patch.object(
        scope, "get_agent_knowledge_sources",
        return_value={"local": True, "aidp": False},
        side_effect=versions.ValidationError("invalid dependency") if invalid_dependencies else None,
    )
    resolve_batch = mocker.patch.object(scope, "get_published_knowledge_sources")
    by_ids = mocker.patch.object(versions, "query_agent_info_by_ids", side_effect=lambda tenant, ids: [
        deepcopy(row) for row in agents if row["tenant_id"] == tenant and row["agent_id"] in ids
    ])

    visible = await versions.get_published_agent_for_chat(["a"], "reader", 1)
    hidden = await versions.get_published_agent_for_chat(["a"], "reader", 6)

    assert visible is not None
    assert visible["current_version_no"] == 3
    assert visible["knowledge_sources"] == {"local": not invalid_dependencies, "aidp": False}
    assert hidden is None
    resolve_sources.assert_called_once_with(1, "a", 3)
    resolve_batch.assert_not_called()
    assert [call.args for call in by_ids.call_args_list] == [("a", [1]), ("a", [6])]
    assert [call.args for call in batch_versions.call_args_list] == [([1], "a"), ([], "a")]
    assert [call.args for call in batch_snapshots.call_args_list] == [({1: 3}, "a"), ({}, "a")]
    versions.query_all_agent_info_by_tenant_id.assert_not_called()
