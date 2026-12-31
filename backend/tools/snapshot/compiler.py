# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Serialize an authorized Agent resource tree for execution in Runtime."""

from functools import cache

from pydantic import PrivateAttr
from pydantic_core import PydanticSerializationError

from agentos.protocol import (
    ANALYSIS_TOOL_BINDING_PREFIX, KNOWLEDGE_TOOL_BINDING_PREFIX, AgentResource, AnalysisToolBinding,
    EvaluationAgentOptions, EvaluationAnalysisTool, EvaluationFileTool, EvaluationSkillTool,
    ExternalA2AExecutionBinding, FileToolDescription, KnowledgeSearchBinding, MCPExecutionBinding,
    ModelBindings, ParallelExecutorBinding, PreparedAgentRun, PreparedConversationScope, PreparedEvaluationRun,
    PreparedMemorySearch, RunHistoryMessage, RunInput, SkillDerivedMCPBinding, SkillExecutionBinding, ToolBinding,
    ToolCallerContext, WorkbenchSkillBinding, memory_context_requires_search,
)
from contracts.constants import environment
from contracts.errors.exceptions import SnapshotCompilationError, ValidationError
from tools.snapshot.a2a import external_agent_execution_revision
from tools.snapshot.langchain import export_langchain_tool
from tools.snapshot.local_tool import export_local_tool, export_scoped_shared_aidp
from tools.snapshot.models import _load_default_llm, export_model_binding
from nexent.core.agents.orchestration.builtin_tools import (
    AUTOMATION_PROPOSAL_TOOL, PLAN_TOOL_NAMES, SANDBOX_COMMAND_TOOL, STORE_MEMORY_TOOL, build_automation_proposal_tool, is_plan_tool_config,
    build_parallel_executor_tool_config, build_plan_tool_configs, build_sandbox_command_tool_config, build_store_memory_tool,
)
from tools.knowledge.search import MANAGED_KNOWLEDGE_TOOL_CLASSES
from tools.local.langchain import (
    discover_langchain_plugin_refs, read_bound_langchain_tools, read_skill_derived_langchain_tools,
)
from tools.local.execution import is_catalog_local_tool
from tools.snapshot.mcp import (
    MCP_ARGUMENT_OVERRIDES, apply_mcp_argument_overrides, apply_mcp_tool_description_fallback, build_mcp_tool,
    mcp_binding_identity,
    mcp_execution_revision, select_mcp_server,
)
from infrastructure.rdb.local_tool_records import (
    read_bound_local_tools, read_skill_derived_local_tools, read_workbench_default_aidp_tools,
)
from infrastructure.rdb.mcp_execution_records import (
    read_bound_mcp_tools, read_mcp_execution_servers, read_skill_derived_mcp_tools,
)
from infrastructure.rdb.skill_execution_records import read_bound_skills
from infrastructure.rdb.workbench_skill_records import read_workbench_derived_tools
from tools.local.aidp import SCOPED_SHARED_AIDP_CATALOG_ID
from tools.local.system_descriptions import read_system_tool_descriptions, system_tool_description
from tools.skill.execution import capture_skill_files, model_readable_skill_files, skill_execution_revision, validate_skill_context
from tools.skill.versions import LocalSkillFiles, capture_cached_skill_files
from permission.identity.tool_caller import resolve_tool_user_context
from nexent.core.agents.prompt.composer import EXECUTOR_CONTEXT_IDS


class LocalPreparedAgentRun(PreparedAgentRun):
    """Runtime-owned file captures stay out of the portable AgentOS request."""

    _skill_files: dict[str, LocalSkillFiles] = PrivateAttr(default_factory=dict)


def _file_tool_binding(tool):
    builtin = next((item for item in EvaluationFileTool if item.value == tool.name), None)
    if builtin is None or tool.class_name != builtin.class_name or tool.source != "builtin":
        return None
    if (set(tool.params or {}) - {"workspace_path"}) or (set(tool.metadata or {}) - {
        "workspace_path", "minio_client", "user_id", "tenant_id", "run_id", "validate_url_access",
    }):
        return None
    return _builtin_binding(tool)


def _builtin_binding(tool):
    description = FileToolDescription(
        description=tool.description, description_zh=tool.description_zh,
        inputs=tool.inputs, output_type=tool.output_type,
    )
    return ToolBinding(tool_id=tool.name, version="1", parameters=description.model_dump(mode="json"))


def export_analysis_binding(tool):
    builtin = EvaluationAnalysisTool.for_class_name(tool.class_name)
    if builtin is None or tool.source != "local":
        raise ValueError("Unsupported analysis tool configuration")
    descriptor = AnalysisToolBinding.model_validate((tool.metadata or {}).get("prepared_analysis"))
    tool_id = builtin.value if tool.name == builtin.value else f"{ANALYSIS_TOOL_BINDING_PREFIX}{builtin.value}/{tool.name}"
    return ToolBinding(tool_id=tool_id, version="1", parameters=descriptor.model_dump(mode="json"))


def _export_parallel_executor_binding(tool, tenant_id):
    binding = ParallelExecutorBinding.model_validate(tool.params)
    description_en, description_zh = system_tool_description(
        read_system_tool_descriptions(tenant_id), "parallel_executor",
    )
    if tool != build_parallel_executor_tool_config(
        binding.default_timeout_seconds, description=description_en, description_zh=description_zh,
    ):
        raise ValueError("Unsupported parallel executor configuration")
    return ToolBinding(tool_id="parallel_executor", version="1", parameters=binding.model_dump())


def _export_mcp_binding(tool, candidates, servers, agent, tenant_id, tool_servers):
    matching = [row for row in candidates if row["name"] == tool.name]
    if len(matching) != 1:
        raise ValueError("MCP tool differs from its persisted binding")
    row = matching[0]
    persisted = build_mcp_tool(row)
    metadata = tool.metadata or {}
    overrides = metadata.get(MCP_ARGUMENT_OVERRIDES)
    expected = apply_mcp_tool_description_fallback(
        apply_mcp_argument_overrides(persisted, overrides), row,
    )
    if (metadata.keys() - {MCP_ARGUMENT_OVERRIDES}
            or expected != tool.model_copy(update={"metadata": None})):
        raise ValueError("MCP tool differs from its persisted binding")
    # The callable map is shared by the root, its children and Skill-derived tools.
    server_id, host = select_mcp_server(
        servers, persisted.usage, tenant_id, bound_server_ids={sid for sid, _ in tool_servers.values()},
    )
    origin_name = row["origin_name"] or persisted.class_name
    target = (server_id, origin_name)
    if tool_servers.setdefault(tool.class_name, target) != target:
        raise ValueError("Ambiguous MCP callable")
    # Sign new bindings with v2. Runtime also accepts legacy v1 revisions.
    revision = mcp_execution_revision(
        tenant_id, agent.agent_id, agent.version_no, mcp_binding_identity(row), persisted,
        origin_name, server_id, host, projection="v2",
    )
    common = {"tool_name": tool.name, "server_id": server_id, "revision": revision}
    if overrides:
        common["argument_overrides"] = overrides
    if "workbench_skill_ids" in row or "skill_instance_ids" in row:
        reference = SkillDerivedMCPBinding(tool_id=row["tool_id"], **common)
        version = "3" if "workbench_skill_ids" in row else "2"
    else:
        reference = MCPExecutionBinding(instance_id=row["tool_instance_id"], **common)
        version = "1"
    return ToolBinding(tool_id="mcp", version=version, parameters=reference.model_dump(mode="json", exclude_unset=True))


def _workbench_skill_row(skill):
    return {"skill_id": skill.skill_id, "name": skill.name, "description": skill.description,
            "config": dict(skill.config_values), "tool_ids": sorted(skill.tool_ids),
            **({"shared_tool": dict(skill.shared_tool)} if skill.shared_tool else {})}


def _export_skill_bindings(agent, tenant_id, context_items, workbench_skills=(), local_skill_files=None):
    tools = [tool for tool in agent.tools if tool.name in set(EvaluationSkillTool)]
    if not tools and not workbench_skills:
        validate_skill_context(context_items, [])
        return []
    if {tool.name for tool in tools} != set(EvaluationSkillTool) or len(tools) != len(EvaluationSkillTool):
        raise ValueError("Incomplete evaluation skill tools")

    if workbench_skills:
        rows = [_workbench_skill_row(skill) for skill in workbench_skills]
    else:
        rows = read_bound_skills(agent.agent_id, agent.version_no, tenant_id)
    configs = {row["name"]: row["config"] for row in rows}
    skill_name_to_id = {
        row["name"]: row["skill_id"]
        for row in rows
        if row.get("name") and row.get("skill_id") is not None
    }
    if not rows or len(configs) != len(rows):
        raise ValueError("Ambiguous evaluation skill bindings")
    validate_skill_context(context_items, rows)

    shared_names = sorted(row["name"] for row in rows if row.get("shared_tool") or row.get("uses_shared_tool_config"))
    metadata = {"agent_id": agent.agent_id, "tenant_id": tenant_id, "version_no": agent.version_no}
    for tool in tools:
        builtin = EvaluationSkillTool(tool.name)
        expected = {
            "local_skills_dir": environment.CONTAINER_SKILLS_PATH,
            "authorized_skill_names": sorted(configs),
        }
        actual = dict(tool.params or {})
        if builtin is EvaluationSkillTool.SCRIPT:
            actual.pop("workspace_path", None)
        if builtin in (EvaluationSkillTool.SCRIPT, EvaluationSkillTool.GUIDE):
            expected["isolated_skills_root"] = False
        else:
            expected["config_overrides"] = configs
        if builtin is EvaluationSkillTool.GUIDE and shared_names:
            expected["shared_config_skill_names"] = shared_names
        if builtin in {EvaluationSkillTool.SCRIPT, EvaluationSkillTool.GUIDE} and "skill_name_to_id" in actual:
            expected["skill_name_to_id"] = skill_name_to_id if actual["skill_name_to_id"] else {}
        if (tool.class_name != builtin.class_name or tool.source != "builtin" or tool.usage != "builtin"
                or tool.metadata != metadata or actual != expected):
            raise ValueError("Unsupported evaluation skill tool configuration")

    captures = {skill.skill_id: skill for skill in workbench_skills}
    capture_files = capture_cached_skill_files if local_skill_files is not None else capture_skill_files
    refs = []
    for row in rows:
        if workbench_skills:
            skill = captures[row["skill_id"]]
            owner = skill.owner_tenant_id
            files = model_readable_skill_files(dict(skill.files), shared=bool(row.get("shared_tool")))
        else:
            owner = tenant_id
            files = model_readable_skill_files(capture_files(owner, row["name"]), shared=bool(row.get("uses_shared_tool_config")))
        revision = skill_execution_revision(tenant_id, agent.agent_id, agent.version_no, row, files)
        if local_skill_files is not None:
            local_skill_files[revision] = LocalSkillFiles(owner, row["description"], tuple(files.items()))
        refs.append(WorkbenchSkillBinding(skill_id=row["skill_id"], revision=revision) if workbench_skills else
                    SkillExecutionBinding(instance_id=row["instance_id"], revision=revision))
    return refs


def _export_memory_search(agent, allow_memory):
    events = agent.pre_run_tool_events
    if not events:
        return None
    if not allow_memory or len(events) != 2:
        raise ValueError("Unsupported prepared resource")
    tool, result = events
    arguments = tool.get("tool_arguments")
    if not isinstance(arguments, dict):
        raise ValueError("Invalid prepared Memory search")
    search = PreparedMemorySearch(query=arguments.get("query"), result=result.get("content"))
    if events != search.observer_events():
        raise ValueError("Invalid prepared Memory search")
    return search


def _export_resource(
    agent, aliases, tenant_id, language, read_servers, tool_servers, *, allow_public_tools=False, allow_memory=False,
    allow_debug_planning=False, workbench_skills=(), workbench_knowledge_tools=None, allow_sandbox_policy=False,
    user_id=None, northbound_run=False, allow_workbench_default_aidp=False, local_skill_files=None,
):
    allow_workbench_default_aidp = allow_workbench_default_aidp and agent.origin == "SYSTEM"
    if agent.sandbox_policy and not allow_sandbox_policy:
        raise ValueError("Unsupported prepared resource")
    memory_search = _export_memory_search(agent, allow_memory)
    plan_tools = [tool for tool in agent.tools if is_plan_tool_config(tool)]
    if plan_tools or agent.enable_planning:
        if not ((allow_public_tools or allow_debug_planning) and agent.enable_planning
                and len(plan_tools) == len(PLAN_TOOL_NAMES)):
            raise ValueError("Unsupported prepared planning scope")
        expected = {tool.name: tool for tool in build_plan_tool_configs()}
        if set(expected) != {tool.name for tool in plan_tools} or any(
            tool.class_name != expected[tool.name].class_name or tool.source != expected[tool.name].source
            or tool.params or tool.metadata
            for tool in plan_tools
        ):
            raise ValueError("Unsupported prepared planning tools")

    proposal_tools = [tool for tool in agent.tools if tool.name == AUTOMATION_PROPOSAL_TOOL]
    if proposal_tools and (not allow_public_tools or proposal_tools != [build_automation_proposal_tool()]):
        raise ValueError("Unsupported prepared automation proposal binding")

    profile = agent.model_dump(mode="json", include=set(EvaluationAgentOptions.model_fields))
    context_items = profile.get("context_items")
    if context_items is not None:
        portable_items = [item for item in context_items if item["id"] not in EXECUTOR_CONTEXT_IDS]
        if len(portable_items) != len(context_items):
            profile.update(context_items=portable_items, render_executor_context=True)
    refs = _export_skill_bindings(agent, tenant_id, profile.get("context_items"), workbench_skills, local_skill_files)
    skill_refs = [] if workbench_skills else refs
    local_scope = (agent.agent_id, agent.version_no, tenant_id)
    try:
        mounted_tools = read_workbench_derived_tools(
            *local_scope, [_workbench_skill_row(skill) for skill in workbench_skills],
        ) if workbench_skills else []
    except ValidationError as exc:
        raise ValueError("Workbench Skill tool configuration changed") from exc
    if workbench_knowledge_tools is not None:
        selected = {
            (row["source"], row["name"]) for row in workbench_knowledge_tools if row.get("class_name") in MANAGED_KNOWLEDGE_TOOL_CLASSES
        }
        mounted_tools = [
            row for row in mounted_tools
            if row["class_name"] not in MANAGED_KNOWLEDGE_TOOL_CLASSES or (row["source"], row["name"]) in selected
        ]
    compiled_tools = {(tool.source, tool.name) for tool in agent.tools}
    if any((row["source"], row["name"]) not in compiled_tools for row in mounted_tools):
        raise ValueError("Workbench Skill tool was omitted by the compiled scope")
    tools = []
    mcp_names = [tool.name for tool in agent.tools if tool.source == "mcp" and not is_plan_tool_config(tool)]
    candidates = read_bound_mcp_tools(agent.agent_id, agent.version_no, tenant_id, mcp_names) if mcp_names else []
    unresolved = sorted(set(mcp_names) - {row["name"] for row in candidates})
    authorized = {ref.instance_id for ref in skill_refs}
    if unresolved and authorized:
        candidates.extend(
            row for row in read_skill_derived_mcp_tools(agent.agent_id, agent.version_no, tenant_id, unresolved)
            if set(row["skill_instance_ids"]) <= authorized
        )
    candidates.extend(row for row in mounted_tools if row["source"] == "mcp" and row["name"] in mcp_names)
    mcp_servers = read_servers(tenant_id) if mcp_names else []
    local_names = [
        tool.name for tool in agent.tools
        if is_catalog_local_tool(tool)
        and SCOPED_SHARED_AIDP_CATALOG_ID not in (tool.metadata or {})
    ]
    local_candidates = read_bound_local_tools(*local_scope, local_names) if local_names else []
    if (allow_workbench_default_aidp and "aidp_search" in local_names
            and not any(row["name"] == "aidp_search" for row in local_candidates)):
        local_candidates.extend(read_workbench_default_aidp_tools(agent.agent_id, agent.version_no))
    unresolved_local = sorted(set(local_names) - {row["name"] for row in local_candidates})
    if unresolved_local and authorized:
        local_candidates.extend(
            row for row in read_skill_derived_local_tools(*local_scope, unresolved_local)
            if set(row["skill_instance_ids"]) <= authorized
        )
    mounted_local = [row for row in mounted_tools if row["source"] == "local" and row["name"] in local_names]
    scoped_tool_ids = {row["tool_id"] for row in mounted_local if row.get("tool_instance_id") is not None}
    local_candidates = [row for row in local_candidates if row["tool_id"] not in scoped_tool_ids] + mounted_local
    langchain_names = [tool.name for tool in agent.tools if tool.source == "langchain"]
    langchain_candidates = read_bound_langchain_tools(*local_scope, langchain_names) if langchain_names else []
    unresolved_langchain = sorted(set(langchain_names) - {row["name"] for row in langchain_candidates})
    if unresolved_langchain and authorized:
        langchain_candidates.extend(
            row for row in read_skill_derived_langchain_tools(*local_scope, unresolved_langchain)
            if set(row["skill_instance_ids"]) <= authorized
        )
    langchain_candidates.extend(
        row for row in mounted_tools if row["source"] == "langchain" and row["name"] in langchain_names
    )
    plugins = discover_langchain_plugin_refs(set(langchain_names)) if langchain_names else {}
    system_descriptions = read_system_tool_descriptions(tenant_id)
    store_description_en, store_description_zh = system_tool_description(
        system_descriptions, STORE_MEMORY_TOOL,
    )
    for tool in agent.tools:
        if is_plan_tool_config(tool):
            binding = ToolBinding(tool_id=tool.name, version="1")
        elif tool.source == "mcp":
            binding = _export_mcp_binding(tool, candidates, mcp_servers, agent, tenant_id, tool_servers)
        elif tool.source == "langchain":
            binding = export_langchain_tool(tool, langchain_candidates, plugins, *local_scope)
        elif tool.class_name == "KnowledgeBaseSearchTool" and tool.source == "local":
            descriptor = KnowledgeSearchBinding.model_validate((tool.metadata or {}).get("prepared_knowledge_search"))
            tool_id = tool.name if tool.name == "knowledge_base_search" else KNOWLEDGE_TOOL_BINDING_PREFIX + tool.name
            binding = ToolBinding(tool_id=tool_id, version="2", parameters=descriptor.model_dump(mode="json"))
        elif tool.name == "aidp_search" and SCOPED_SHARED_AIDP_CATALOG_ID in (tool.metadata or {}):
            binding = export_scoped_shared_aidp(
                tool, agent.agent_id, agent.version_no, tenant_id, language,
                allow_workbench_default_aidp=allow_workbench_default_aidp,
            )
        elif is_catalog_local_tool(tool):
            binding = export_local_tool(tool, local_candidates, agent.agent_id, agent.version_no, tenant_id, language, user_id=user_id)
        elif EvaluationAnalysisTool.for_class_name(tool.class_name) is not None:
            binding = export_analysis_binding(tool)
        elif tool.name == SANDBOX_COMMAND_TOOL and tool == build_sandbox_command_tool_config():
            binding = ToolBinding(tool_id=SANDBOX_COMMAND_TOOL, version="1")
        elif tool.name == "parallel_executor":
            binding = _export_parallel_executor_binding(tool, tenant_id)
        elif tool.name == AUTOMATION_PROPOSAL_TOOL:
            binding = ToolBinding(tool_id=tool.name, version="1")
        elif tool.name == STORE_MEMORY_TOOL and allow_memory and tool == build_store_memory_tool(
            tool.metadata, description=store_description_en, description_zh=store_description_zh,
        ):
            binding = ToolBinding(tool_id=STORE_MEMORY_TOOL, version="1")
        elif tool.name in set(EvaluationSkillTool):
            binding = _builtin_binding(tool)
        else:
            binding = _file_tool_binding(tool)
        if binding is None:
            raise ValueError("Unsupported evaluation tool")
        tools.append(binding)

    context_config = profile.get("context_manager_config")
    if context_config is not None:
        for key in ("history_summary_sink", "history_summary_status_sink"):
            if context_config.pop(key, None) is not None:
                raise ValueError("Unsupported evaluation callback")
    memory_items = [
        item for item in profile.get("context_items") or [] if item["type"] in {"memory", "long_term_memory"}
    ]
    if memory_items and (not allow_memory or (
        memory_search is None and any(memory_context_requires_search(item) for item in memory_items)
    )):
        raise ValueError("Unsupported evaluation context")

    aliases.setdefault(agent.model_name, None)
    return AgentResource(
        agent_id=agent.agent_id, version_no=agent.version_no, name=agent.name,
        description=agent.description, prompt_templates=agent.prompt_templates or {},
        max_steps=agent.max_steps, tools=tools, skill_refs=skill_refs, model_alias=agent.model_name,
        workbench_skill_refs=refs if workbench_skills else [],
        invocation_name=agent.invocation_name, runtime_ref=agent.runtime_ref, origin=agent.origin,
        northbound_run=northbound_run,
        memory_search=memory_search,
        sandbox_policy=agent.sandbox_policy or None,
        evaluation_options=EvaluationAgentOptions(**profile),
        subagents=[
            _export_resource(
                child, aliases, tenant_id, language, read_servers, tool_servers, allow_memory=allow_memory, user_id=user_id,
                allow_sandbox_policy=allow_sandbox_policy, northbound_run=northbound_run,
                local_skill_files=local_skill_files,
            )
            for child in agent.worker_agents
        ],
        external_a2a=[
            ExternalA2AExecutionBinding(
                agent_id=int(external.agent_id), invocation_name=external.invocation_name,
                revision=external_agent_execution_revision(external, tenant_id, agent.agent_id),
            )
            for external in agent.external_a2a_agents
        ],
    )


def compile_snapshot(
    agent, models, query, history, *, tenant_id, conversation_id, language, user_id=None, run_input=None,
    agent_model_overrides=None, prepared_conversation: PreparedConversationScope | None = None,
    root_generation=None, turn_generation=None, source_model_alias=None, workbench_skills=(),
    allow_debug_planning=False, workbench_knowledge_tools=None, catalog_model_versions=None,
    workbench_debug=False,
    model_parameter_preferences=None, northbound_run=False, local_skill_versions=False, load_default_llm=_load_default_llm,
    resolve_tool_identity=resolve_tool_user_context,
) -> PreparedAgentRun | PreparedEvaluationRun:
    stage = "resource"
    try:
        aliases = {}
        local_skill_files = {} if local_skill_versions and prepared_conversation is not None else None
        resource = _export_resource(
            agent, aliases, tenant_id, language, cache(read_mcp_execution_servers), {},
            allow_public_tools=prepared_conversation is not None,
            allow_memory=prepared_conversation is not None,
            allow_debug_planning=allow_debug_planning,
            workbench_skills=workbench_skills,
            workbench_knowledge_tools=workbench_knowledge_tools,
            allow_sandbox_policy=True, user_id=user_id, northbound_run=northbound_run,
            local_skill_files=local_skill_files,
            allow_workbench_default_aidp=(
                workbench_debug or (
                    prepared_conversation is not None and prepared_conversation.workbench_config_version is not None
                )
            ),
        )
        stage = "model"
        bindings = [
            export_model_binding(
                alias, models, tenant_id, resource, agent_model_overrides,
                root_generation=root_generation if alias == agent.model_name else None,
                turn_generation=turn_generation if alias == agent.model_name else None, source_alias=source_model_alias,
                catalog_model_versions=catalog_model_versions, load_default_llm=load_default_llm,
                model_parameter_preferences=model_parameter_preferences if alias == agent.model_name else None,
            )
            for alias in aliases
        ]
        stage = "identity"
        identity = resolve_tool_identity(agent, user_id, tenant_id) if user_id is not None else None
        tool_caller = ToolCallerContext(**{
            key: identity[key] for key in ToolCallerContext.model_fields if key in identity
        }) if identity is not None else None
        stage = "input"
        fields = dict(
            mode="nexent", language=language, resource=resource, tool_caller=tool_caller,
            models=ModelBindings(llm=bindings[0], additional_llms=bindings[1:]),
            input=run_input or RunInput(
                query=query, history=[RunHistoryMessage(role=item.role, content=item.content) for item in (history or [])],
            ),
        )
        if prepared_conversation is not None:
            conversation = prepared_conversation.model_dump()
            if not getattr(agent, "automatic_memory_enabled", True):
                conversation["memory_enabled"] = None
            if local_skill_files:
                run = LocalPreparedAgentRun(**fields, **conversation)
                run._skill_files = local_skill_files
                return run
            return PreparedAgentRun(**fields, **conversation)
        return PreparedEvaluationRun(**fields, conversation_id=conversation_id if conversation_id is not None else 0)
    except (LookupError, OSError, TypeError, ValueError, PydanticSerializationError) as exc:
        raise SnapshotCompilationError(stage, exc) from exc
