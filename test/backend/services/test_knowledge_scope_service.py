# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

from unittest.mock import patch
from types import SimpleNamespace

import pytest

from contracts.knowledge import ConversationKnowledgeScopeRequest
from contracts.tool import ToolParamsRequest
from contracts.errors.exceptions import ValidationError
from management.services.knowledge_base.scope import (
    ResolvedKnowledgeScope,
    STATIC_SCOPE_PATTERN,
    _merge_tool_params,
    _parse_list,
    _resolve_aidp_override,
    _resolve_local_override,
    _tool_default,
    _walk_agent_tree,
    build_runtime_knowledge_resources,
    get_agent_knowledge_capabilities,
    resolve_root_version,
    resolve_knowledge_scope,
    resolve_executable_knowledge_scope,
)


def test_executable_roots_use_runtime_refs_without_agent_repository_reads(mocker):
    """UT-BE-WB-016/UT-BE-WB-023: same-name system nodes retain separate scopes."""
    from nexent.core.agents.contracts.config import AgentConfig, ToolConfig

    def node(ref, index):
        return AgentConfig(
            runtime_ref=ref, origin="SYSTEM", name="same-name", description="test", model_name="model",
            tools=[ToolConfig(class_name="KnowledgeBaseSearchTool", name="search", params={"index_names": [index]},
                              metadata={"allowed_index_names": [index], "untouched": "value"})],
        )

    root = node("system:root", "root-index")
    root.worker_agents = [node("system:child", "child-index")]
    before = root.model_dump()
    walk = mocker.patch("management.services.knowledge_base.scope._walk_agent_tree")
    version = mocker.patch("management.services.knowledge_base.scope.resolve_root_version")
    mocker.patch("management.services.knowledge_base.scope.ElasticSearchService.filter_accessible_indices",
                 side_effect=lambda indices, **_kwargs: indices)
    mocker.patch("management.services.knowledge_base.scope.get_knowledge_name_map_by_index_names", return_value={})
    scope = ConversationKnowledgeScopeRequest.model_validate({"local": {"mode": "inherit"}, "aidp": {"mode": "disabled"}})
    compiled, resolution = resolve_executable_knowledge_scope(root, scope, tenant_id="tenant", user_id="user")
    assert compiled.tools[0].params["index_names"] == ["root-index"]
    assert compiled.worker_agents[0].tools[0].params["index_names"] == ["child-index"]
    assert set(resolution.tool_params.agents) == {"system:root", "system:child"}
    assert root.model_dump() == before
    walk.assert_not_called()
    version.assert_not_called()

    disabled = scope.model_copy(deep=True)
    disabled.local.mode = "disabled"
    cleared, _ = resolve_executable_knowledge_scope(root, disabled, tenant_id="tenant", user_id="user")
    for agent in [cleared, *cleared.worker_agents]:
        assert agent.tools[0].params["index_names"] == []
        assert agent.tools[0].metadata["allowed_index_names"] == []
        assert agent.tools[0].metadata["untouched"] == "value"
    assert root.model_dump() == before


@pytest.mark.parametrize("child_ref", [None, "system:root"])
def test_executable_knowledge_rejects_ambiguous_runtime_identity(child_ref, mocker):
    """UT-BE-WB-023: invalid executable identity fails before resource access."""
    from nexent.core.agents.contracts.config import AgentConfig

    root = AgentConfig(runtime_ref="system:root", name="root", description="test", model_name="model", tools=[])
    root.worker_agents = [root.model_copy(update={"runtime_ref": child_ref})]
    resolve = mocker.patch("management.services.knowledge_base.scope.resolve_knowledge_scope")
    with pytest.raises(ValidationError):
        resolve_executable_knowledge_scope(root, ConversationKnowledgeScopeRequest(), tenant_id="tenant", user_id="user")
    resolve.assert_not_called()


def _agent_tree():
    return [{
        "agent_id": 7,
        "version_no": 3,
        "agent_name": "root-agent",
        "tools": [
            {
                "class_name": "KnowledgeBaseSearchTool",
                "name": "knowledge_base_search",
                "params": [{"name": "index_names", "default": ["default-index"]}],
            },
            {
                "class_name": "AidpSearchTool",
                "name": "aidp_search",
                "params": [{"name": "kds_list", "default": ["default-kds"]}],
            },
        ],
    }]


@patch("management.services.knowledge_base.scope._walk_agent_tree", return_value=_agent_tree())
@patch("management.services.knowledge_base.scope._resolve_local_override")
def test_override_projects_only_selected_local_indices(mock_local_override, _mock_tree):
    mock_local_override.return_value = ([{
        "knowledge_id": 12,
        "index_name": "selected-index",
        "knowledge_name": "Selected KB",
        "embedding_model_id": 9,
    }], [])
    scope = ConversationKnowledgeScopeRequest.model_validate({
        "local": {"mode": "override", "knowledge_ids": ["12"]},
        "aidp": {"mode": "disabled", "kds_ids": []},
    })

    resolved = resolve_knowledge_scope(
        scope=scope,
        agent_id=7,
        tenant_id="tenant",
        user_id="user",
        version_no=3,
        is_debug=False,
    )

    tools = resolved.tool_params.agents["root-agent"].tools
    assert tools["knowledge_base_search"]["index_names"] == ["selected-index"]
    assert tools["aidp_search"]["kds_list"] == []
    assert resolved.local_knowledge_ids == ["12"]
    assert resolved.local_index_names == ["selected-index"]
    assert resolved.aidp_disabled is True


@patch("management.services.knowledge_base.scope._walk_agent_tree", return_value=_agent_tree())
@patch(
    "management.services.knowledge_base.scope._resolve_aidp_access_snapshot",
    return_value=SimpleNamespace(
        accessible_id_set={"default-kds", "user-selected-kds"},
        name_to_id={
            "Default AIDP": "default-kds",
            "User selected": "user-selected-kds",
        },
    ),
)
def test_aidp_override_can_select_accessible_kds_outside_agent_default(
    _mock_snapshot, _mock_tree
):
    scope = ConversationKnowledgeScopeRequest.model_validate({
        "local": {"mode": "disabled", "knowledge_ids": []},
        "aidp": {"mode": "override", "kds_ids": ["user-selected-kds"]},
    })

    resolved = resolve_knowledge_scope(
        scope=scope,
        agent_id=7,
        tenant_id="tenant",
        user_id="user",
        version_no=3,
        is_debug=False,
    )

    tools = resolved.tool_params.agents["root-agent"].tools
    assert tools["aidp_search"]["kds_list"] == ["user-selected-kds"]
    assert resolved.aidp_kds_ids == ["user-selected-kds"]
    assert resolved.aidp_display_names == ["User selected"]


@patch("management.services.knowledge_base.scope._walk_agent_tree", return_value=_agent_tree())
@patch("management.services.knowledge_base.scope.resolve_root_version", return_value=3)
@patch(
    "management.services.knowledge_base.scope.get_knowledge_info_by_tenant_id",
    return_value=[{
        "knowledge_id": 12,
        "index_name": "default-index",
    }],
)
@patch(
    "management.services.knowledge_base.scope.ElasticSearchService.filter_accessible_indices",
    return_value=["default-index"],
)
@patch(
    "management.services.knowledge_base.scope._filter_accessible_aidp_ids",
    return_value=["default-kds"],
)
def test_capabilities_include_stable_revision(
    _mock_aidp, _mock_accessible, _mock_records, _mock_version, _mock_tree
):
    first = get_agent_knowledge_capabilities(7, "tenant", None, user_id="user")
    second = get_agent_knowledge_capabilities(7, "tenant", None, user_id="user")

    assert first["sources"]["local"]["max_select"] == 50
    assert first["sources"]["aidp"]["max_select"] == 10
    assert first["sources"]["local"]["default_knowledge_ids"] == ["12"]
    assert first["sources"]["local"]["default_range_values"] == ["default-index"]
    assert first["capability_revision"] == second["capability_revision"]
    assert len(first["capability_revision"]) == 16
    assert first["legacy_prompt_warning"]["detected"] is False


@patch(
    "management.services.knowledge_base.scope._walk_agent_tree",
    return_value=[{
        **_agent_tree()[0],
        "has_static_scope_reference": True,
    }],
)
@patch("management.services.knowledge_base.scope.resolve_root_version", return_value=3)
def test_capabilities_report_legacy_static_scope(_mock_version, _mock_tree):
    result = get_agent_knowledge_capabilities(7, "tenant", None)

    assert result["legacy_prompt_warning"] == {
        "detected": True,
        "affected_agent_ids": [7],
        "reason_code": "STATIC_KNOWLEDGE_SCOPE_REFERENCE",
    }


def test_static_scope_scanner_uses_high_confidence_assignment_pattern():
    assert STATIC_SCOPE_PATTERN.search('index_names=["fixed-index"]')
    assert STATIC_SCOPE_PATTERN.search('kds_list: ["fixed-kds"]')
    assert not STATIC_SCOPE_PATTERN.search("Do not use fixed index_names values")


def test_ut_be_fps_014_runtime_resource_names_are_sanitized_and_bounded():
    resolved = ResolvedKnowledgeScope(
        desired_scope={},
        tool_params=ToolParamsRequest(agents={}),
        local_display_names=["first\nname\x00", "\u200bsecond"],
        aidp_display_names=[f"aidp-{index}" for index in range(20)],
    )

    data = build_runtime_knowledge_resources(resolved)

    assert "first name" in data["local_display_names"]
    assert "\x00" not in str(data)
    assert "\u200b" not in str(data)
    assert len(data["aidp_display_names"]) == 10
    assert "aidp-10" not in data["aidp_display_names"]
    assert set(data) == {
        "local_capable", "aidp_capable", "local_disabled", "aidp_disabled",
        "local_display_names", "aidp_display_names",
    }


@patch("management.services.knowledge_base.scope.query_current_version_no", return_value=8)
def test_root_version_resolution(mock_current_version):
    assert resolve_root_version(1, "tenant", 4, False) == 4
    assert resolve_root_version(1, "tenant", None, True) == 0
    assert resolve_root_version(1, "tenant", None, False) == 8
    mock_current_version.assert_called_once_with(agent_id=1, tenant_id="tenant")


def test_list_and_tool_default_parsing_is_defensive():
    assert _parse_list(None) == []
    assert _parse_list('["a", 2, ""]') == ["a", "2"]
    assert _parse_list("not-json") == []
    assert _parse_list({"not": "a-list"}) == []
    assert _tool_default(
        {"params": [{"name": "index_names", "default": '["index-a"]'}]},
        "index_names",
    ) == ["index-a"]
    assert _tool_default({"params": []}, "index_names") == []


@patch(
    "management.services.knowledge_base.scope._resolve_runtime_tool_records",
    side_effect=[[{"class_name": "root-tool"}], [{"class_name": "child-tool"}]],
)
@patch(
    "management.services.knowledge_base.scope.resolve_sub_agent_version_no",
    return_value=2,
)
@patch(
    "management.services.knowledge_base.scope.query_sub_agent_relations",
    side_effect=[[{"selected_agent_id": 9}], []],
)
@patch(
    "management.services.knowledge_base.scope.search_agent_info_by_agent_id",
    side_effect=[
        {"name": "root", "prompt": 'index_names: ["fixed"]'},
        {"name": "child"},
    ],
)
def test_walk_agent_tree_resolves_children_and_static_prompt(
    _mock_agent_info,
    _mock_relations,
    _mock_child_version,
    _mock_tools,
):
    nodes = _walk_agent_tree(7, "tenant", 1)

    assert [node["agent_id"] for node in nodes] == [7, 9]
    assert nodes[0]["has_static_scope_reference"] is True
    assert nodes[1]["version_no"] == 2
    assert _walk_agent_tree(7, "tenant", 1, {(7, 1)}) == []


@patch(
    "management.services.knowledge_base.scope.ElasticSearchService.filter_accessible_indices",
    return_value=["index-a"],
)
@patch(
    "management.services.knowledge_base.scope.get_knowledge_info_by_ids_and_tenant",
    return_value=[
        {"knowledge_id": 1, "index_name": "index-a", "embedding_model_id": 3},
        {"knowledge_id": 2, "index_name": "index-b", "embedding_model_id": 3},
    ],
)
def test_local_override_filters_inaccessible_and_invalid_ids(_mock_records, _mock_filter):
    """UT-BE-WB-017: inaccessible IDs are excluded from the effective scope."""
    records, warnings = _resolve_local_override(
        ["1", "2", "invalid"], "user", "tenant"
    )

    assert [record["knowledge_id"] for record in records] == [1]
    assert warnings[0]["count"] == 2


@patch(
    "management.services.knowledge_base.scope.ElasticSearchService.filter_accessible_indices",
    return_value=["index-a", "index-b"],
)
@patch(
    "management.services.knowledge_base.scope.get_knowledge_info_by_ids_and_tenant",
    return_value=[
        {"knowledge_id": 1, "index_name": "index-a", "embedding_model_id": 3},
        {"knowledge_id": 2, "index_name": "index-b", "embedding_model_name": "other"},
    ],
)
def test_local_override_rejects_mixed_embedding_models(_mock_records, _mock_filter):
    with pytest.raises(ValidationError, match="same embedding model"):
        _resolve_local_override(["1", "2"], "user", "tenant")


def test_aidp_override_filters_names_and_reports_removed():
    ids, names, warnings = _resolve_aidp_override(
        ["kds-a", "kds-b"],
        {"kds-a"},
        {"Allowed": "kds-a", "Hidden": "kds-b"},
    )

    assert ids == ["kds-a"]
    assert names == {"Allowed": "kds-a"}
    assert warnings[0]["count"] == 1


def test_merge_tool_params_preserves_non_scope_parameters():
    original = ToolParamsRequest.model_validate({
        "agents": {
            "root-agent": {
                "tools": {"knowledge_base_search": {"top_k": 7}}
            }
        }
    })

    merged = _merge_tool_params(
        original,
        {"root-agent": {"knowledge_base_search": {"index_names": ["a"]}}},
    )

    params = merged.agents["root-agent"].tools["knowledge_base_search"]
    assert params == {"top_k": 7, "index_names": ["a"]}


@patch(
    "management.services.knowledge_base.scope._resolve_aidp_access_snapshot",
    return_value=SimpleNamespace(
        accessible_id_set={"default-kds"},
        name_to_id={"Default AIDP": "default-kds"},
    ),
)
@patch(
    "management.services.knowledge_base.scope.get_knowledge_name_map_by_index_names",
    return_value={"default-index": "Default Local"},
)
@patch(
    "management.services.knowledge_base.scope.ElasticSearchService.filter_accessible_indices",
    return_value=["default-index"],
)
@patch("management.services.knowledge_base.scope._walk_agent_tree", return_value=_agent_tree())
def test_inherit_resolves_each_tool_default_and_display_name(
    _mock_tree,
    _mock_local_filter,
    _mock_local_names,
    _mock_aidp_snapshot,
):
    scope = ConversationKnowledgeScopeRequest()

    resolved = resolve_knowledge_scope(
        scope=scope,
        agent_id=7,
        tenant_id="tenant",
        user_id="user",
        version_no=3,
        is_debug=False,
    )

    assert resolved.local_display_names == ["Default Local"]
    assert resolved.aidp_display_names == ["Default AIDP"]
    assert resolved.warnings == []


@patch(
    "management.services.knowledge_base.scope._walk_agent_tree",
    return_value=[
        {"agent_id": 1, "version_no": 1, "agent_name": None, "tools": []},
        {"agent_id": 2, "version_no": 1, "agent_name": "plain", "tools": []},
    ],
)
def test_missing_capabilities_do_not_warn_for_inherited_scope(_mock_tree):
    resolved = resolve_knowledge_scope(
        scope=ConversationKnowledgeScopeRequest(),
        agent_id=1,
        tenant_id="tenant",
        user_id="user",
        version_no=1,
        is_debug=False,
    )

    assert resolved.warnings == []
    assert resolved.local_capable is False
    assert resolved.aidp_capable is False
    assert resolved.local_index_names == []
    assert resolved.aidp_kds_ids == []


@patch(
    "management.services.knowledge_base.scope._walk_agent_tree",
    return_value=[
        {"agent_id": 1, "version_no": 1, "agent_name": "plain", "tools": []},
    ],
)
@patch(
    "management.services.knowledge_base.scope._resolve_local_override",
    return_value=([], []),
)
def test_missing_capability_warns_for_explicit_override(_mock_local, _mock_tree):
    scope = ConversationKnowledgeScopeRequest.model_validate({
        "local": {"mode": "override", "knowledge_ids": ["12"]},
        "aidp": {"mode": "inherit", "kds_ids": []},
    })

    resolved = resolve_knowledge_scope(
        scope=scope,
        agent_id=1,
        tenant_id="tenant",
        user_id="user",
        version_no=1,
        is_debug=False,
    )

    assert resolved.warnings == [{
        "code": "KNOWLEDGE_SCOPE_CAPABILITY_UNSUPPORTED",
        "source": "local",
        "count": 1,
    }]


def test_runtime_policy_and_empty_resource_variants():
    from nexent.core.agents.prompt.knowledge import render_knowledge_scope_resources

    resolved = ResolvedKnowledgeScope(
        desired_scope={},
        tool_params=ToolParamsRequest(agents={}),
    )
    zh_content = render_knowledge_scope_resources("zh", build_runtime_knowledge_resources(resolved))
    assert "当前会话没有可用知识库资源" in zh_content
    resolved.local_disabled = True
    resolved.aidp_disabled = True
    en_content = render_knowledge_scope_resources("en", build_runtime_knowledge_resources(resolved))
    assert "Knowledge retrieval is disabled for this conversation" in en_content


def test_runtime_resources_only_describe_effective_source():
    from nexent.core.agents.prompt.knowledge import render_knowledge_scope_resources

    resolved = ResolvedKnowledgeScope(
        desired_scope={},
        tool_params=ToolParamsRequest(agents={}),
        local_display_names=["本地1"],
        aidp_disabled=True,
        local_capable=True,
        aidp_capable=True,
    )

    content = render_knowledge_scope_resources("zh", build_runtime_knowledge_resources(resolved))

    assert "本地知识库：" in content
    assert "本地1" in content
    assert "AIDP 知识库" not in content
    assert "当前会话已禁用" not in content


@pytest.mark.parametrize("legacy", [None, {}, {"top_k": 0}, {"top_k": 99}, {"api_key": "unused"}])
def test_retired_retrieval_config_is_not_part_of_knowledge_scope(legacy):
    from contracts.agent import WorkbenchSessionConfig

    raw = {"local": {"mode": "override", "knowledge_ids": ["12"]},
           "aidp": {"mode": "disabled"}, "retrieval_config": legacy}
    scope = ConversationKnowledgeScopeRequest.model_validate(raw)
    assert "retrieval_config" not in scope.model_dump(mode="json")
    assert scope.local.knowledge_ids == ["12"]
    workbench = WorkbenchSessionConfig.model_validate({"mode": "generic_chat", "knowledge_scope": raw})
    dumped = workbench.model_dump(mode="json")["knowledge_scope"]
    assert "retrieval_config" not in dumped
    assert dumped["local"]["knowledge_ids"] == ["12"]
    assert raw["retrieval_config"] == legacy


def test_runtime_local_scope_rejects_ambiguous_index_names(mocker):
    from infrastructure import agent_knowledge_scope as runtime_scope

    read = mocker.patch.object(runtime_scope, "read_knowledge_search_records", return_value=[
        {"index_name": "duplicate", "tenant_id": "tenant"},
        {"index_name": "duplicate", "tenant_id": "platform"},
        {"index_name": "readable", "tenant_id": "tenant"},
        {"index_name": "private", "tenant_id": "tenant"},
    ])
    mocker.patch.object(runtime_scope, "resolve_knowledge_base_permissions", return_value={
        "duplicate": "READ_ONLY", "readable": "CREATOR", "private": None,
    })
    wanted = ["duplicate", "readable", "private", "unknown"]
    assert runtime_scope.filter_accessible_local_indices(wanted, "actor", "tenant") == ["readable"]
    read.assert_called_once_with("tenant", wanted)


def test_runtime_scope_clears_aidp_list_when_catalog_is_unavailable(mocker):
    from infrastructure import agent_knowledge_scope as runtime_scope

    unavailable = mocker.Mock(side_effect=OSError("catalog unavailable"))
    scope = ConversationKnowledgeScopeRequest.model_validate({
        "local": {"mode": "disabled"}, "aidp": {"mode": "override", "kds_ids": ["configured"]},
    })
    tree = [{"agent_name": "root", "tools": [{
        "name": "aidp_search", "class_name": "AidpSearchTool",
        "params": [{"name": "kds_list", "default": ["configured"]}],
    }]}]
    resolved = runtime_scope.resolve_tree_knowledge_scope(
        scope, agent_tree=tree, tenant_id="tenant", user_id="actor", resolve_aidp=unavailable,
    )
    assert resolved.tool_params.agents["root"].tools["aidp_search"]["kds_list"] == []
    assert resolved.aidp_disabled is True
    assert {warning["code"] for warning in resolved.warnings} == {
        "KNOWLEDGE_SCOPE_SOURCE_UNAVAILABLE", "KNOWLEDGE_SCOPE_ITEM_UNAVAILABLE",
    }
    assert tree[0]["tools"][0]["params"][0]["default"] == ["configured"]


def test_scope_checks_common_metadata_after_acl_once_per_ontology(mocker):
    mocker.patch("management.services.knowledge_base.scope._walk_agent_tree", return_value=_agent_tree())
    catalog = SimpleNamespace(
        accessible_id_set={"a", "b", "c"},
        accessible_rows=[
            {"kb_id": kb, "bind_lib_type": "ontology", "bind_lib_id": domain}
            for kb, domain in [("a", 1), ("b", 1), ("c", 2)]
        ],
        name_to_id={},
    )
    mocker.patch("management.services.knowledge_base.scope._resolve_aidp_access_snapshot", return_value=catalog)
    fields = mocker.patch(
        "ext_components.aidp.services.aidp_ontology_metadata_service.list_ontology_metadata_fields_impl",
        return_value={"value": [{"field_name": "area", "field_type": "string"}]},
    )
    condition = {"field_name": "area", "field_type": "string", "operator": "is", "value": "west"}
    scope = ConversationKnowledgeScopeRequest.model_validate({
        "local": {"mode": "disabled"},
        "aidp": {
            "mode": "override", "kds_ids": ["a", "b", "c", "denied"],
            "metadata_filter": {"enabled": True, "conditions": [condition]},
        },
    })

    def resolve():
        return resolve_knowledge_scope(
            scope=scope, agent_id=7, tenant_id="tenant", user_id="user", version_no=3, is_debug=False,
        )

    resolved = resolve()
    assert resolved.aidp_kds_ids == ["a", "b", "c"]
    assert fields.call_count == 2
    tool = resolved.tool_params.agents["root-agent"].tools["aidp_search"]
    assert tool["metadata_filter"]["conditions"] == [condition]
    scope.aidp.metadata_filter.match = "any"
    for unavailable in [[], [{"field_name": "area", "field_type": "number"}]]:
        fields.side_effect = [
            {"value": [{"field_name": "area", "field_type": "string"}]}, {"value": unavailable},
        ]
        with pytest.raises(ValidationError, match="Metadata fields changed"):
            resolve()
    fields.side_effect = None
    catalog.accessible_rows[2].update(bind_lib_type="none", bind_lib_id=0)
    with pytest.raises(ValidationError, match="no bound ontology"):
        resolve()
    scope.aidp.metadata_filter = type(scope.aidp.metadata_filter)(
        enabled=True, conditions=[{"operator": "contains", "value": "west"}]
    )
    fields.reset_mock()
    resolve()
    fields.assert_not_called()


@pytest.mark.parametrize(("method", "enabled"), [
    ("vector_search", False), ("vector_search|full_text_search", False),
    ("graph_search", True), ("vector_search|graph_search", True), ("hybrid_search", True),
])
def test_workbench_knowledge_reports_actual_catalog_channels_when_root_has_no_tool(mocker, method, enabled):
    from management.services.knowledge_base.scope import _workbench_graph_search_enabled

    mocker.patch("contracts.constants.environment.ENABLE_AIDP_KNOWLEDGE", True)
    catalog = mocker.patch(
        "infrastructure.agent_knowledge_scope.read_managed_knowledge_tool",
        return_value={"params": [{"name": "search_method", "default": method}]},
    )
    explicit = {"class_name": "AidpSearchTool", "params": [{"name": "search_method", "default": "vector_search"}]}
    assert _workbench_graph_search_enabled([{"tools": [explicit]}], "tenant") is False
    catalog.assert_not_called()
    assert _workbench_graph_search_enabled([{"tools": []}, {"tools": [explicit]}], "tenant") is enabled
    catalog.assert_called_once_with("tenant", "AidpSearchTool")
