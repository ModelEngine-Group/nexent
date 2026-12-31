# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

from __future__ import annotations

from threading import Event
from typing import Any, Dict, List, Literal, Optional, Union

from pydantic import BaseModel, Field, PrivateAttr

from nexent.core.agents.contracts.config import AgentConfig, ModelConfig
from nexent.core.agents.contracts.identity import RunRole
from nexent.core.models.capacity_budget import ContextBudgetSnapshot
from nexent.core.utils.observer import MessageObserver
from nexent.monitor.run_timing import RunTiming


class AgentHistory(BaseModel):
    role: str = Field(description="Role, can be user or assistant")
    content: str = Field(description="Conversation content")


class AgentRunInfo(BaseModel):
    _parallel_workspace_parent: AgentRunInfo | None = PrivateAttr(default=None)
    _parallel_workspace_containers: dict[str, Any] = PrivateAttr(default_factory=dict)
    _sandbox_commands: Any = PrivateAttr(default=None)
    _sandbox_run_session: Any = PrivateAttr(default=None)
    _retain_workspace: bool = PrivateAttr(default=False)

    run_timing: RunTiming | None = Field(default=None, exclude=True, repr=False)
    run_role: RunRole = Field(default="root", exclude=True,
        description="Internal caller-owned run identity; children cannot initiate user clarification")
    require_remote_isolation: bool = Field(default=False, strict=True, exclude=True,
        description="Trusted Runtime policy requiring verifiable isolation for remote MCP and delegation")
    parallel_child_mode: Optional[Literal["read_only", "sandbox"]] = Field(default=None, exclude=True,
        description="Internal resource mode for a child in a native parallel tool batch")
    preparation_trace: List[Dict[str, Any]] = Field(
        default_factory=list, exclude=True, description="Local preparation phase facts awaiting the authorized worker"
    )
    # Hosts inject deployment values; child runs inherit them without SDK environment reads.
    collaboration_timeout_seconds: float = Field(default=300.0, gt=0, allow_inf_nan=False,
        description="Jiuwen child/A2A queue-plus-execution deadline in seconds, capped by the parent deadline")
    tool_call_timeout_seconds: float = Field(default=300.0, gt=0, allow_inf_nan=False,
        description="Jiuwen outer tool.invoke deadline in seconds, independent of collaboration/A2A/MCP limits")
    local_tool_context: Optional[Any] = Field(default=None, exclude=True, repr=False,
        description="Host-owned local tool state and trusted result lifecycle")
    model_service: Optional[Any] = Field(default=None, exclude=True, repr=False)
    turn_metrics: Optional[Any] = Field(default=None, exclude=True, repr=False)
    model_deadline: Optional[float] = Field(default=None, exclude=True)
    run_result: Optional[Any] = Field(default=None, exclude=True, description="Explicit public runtime result")
    attempt_outcome: Optional[str] = Field(default=None, description="Typed worker outcome for the application host")
    query: str = Field(description="User query")
    model_config_list: List[ModelConfig] = Field(description="List of model configurations")
    observer: MessageObserver = Field(description="Return data")
    agent_config: AgentConfig = Field(description="Detailed Agent configuration")
    mcp_host: Optional[List[Union[str, Dict[str, Any]]]] = Field(
        description="MCP server address(es). Can be a string (URL) or dict with 'url', 'transport', "
        "and optionally 'authorization', 'headers', or 'httpx_client_factory' keys. "
        "Transport can be 'sse' or 'streamable-http'. If string, transport is auto-detected based on URL ending: "
        "URLs ending with '/sse' use 'sse' transport, URLs ending with '/mcp' use 'streamable-http' transport. "
        "Authorization can be provided as 'authorization' (e.g., 'Bearer token') or as 'headers' dict.",
        default=None,
    )
    mcp_request_timeout_seconds: Optional[float] = Field(
        description=(
            "Maximum seconds allowed to establish an MCP connection and complete "
            "the initialization handshake. It does not limit tool execution."
        ),
        default=None,
    )
    history: Optional[List[AgentHistory]] = Field(description="Historical conversation information", default=None)
    stop_event: Event = Field(description="Stop event control")
    cancellation_scope: Optional[Any] = Field(
        description="Run-scoped cancellation and active resource registry",
        default=None,
        exclude=True,
    )
    mcp_tool_timeout_seconds: float = Field(
        description="Hard timeout for one MCP tool invocation",
        default=60.0,
        gt=0,
    )
    mcp_close_timeout_seconds: float = Field(
        description="Maximum wait for an MCP context to close",
        default=5.0,
        gt=0,
    )
    thread_manager: Optional[Any] = Field(
        description="Injected process-local thread manager",
        default=None,
        exclude=True,
    )
    thread_execution_id: Optional[str] = Field(
        description="Process-local managed execution identifier",
        default=None,
        exclude=True,
    )
    thread_future: Optional[Any] = Field(
        description="Process-local managed execution completion handle",
        default=None,
        exclude=True,
    )
    conversation_id: Optional[int] = Field(description="Conversation id for run-scoped persistence", default=None)
    user_id: Optional[str] = Field(description="User id for run-scoped persistence", default=None)
    user_context: Optional[Dict[str, Any]] = Field(
        description="Caller user context (tenant/user/groups) passed through to tools for "
        "tool-side authorization. Hidden from the model; values come only from the "
        "authenticated session, never from model output.",
        default=None,
        exclude=True,
    )
    runtime_metadata: Dict[str, Any] = Field(
        description="Immutable application-resolved runtime metadata snapshot",
        default_factory=dict,
    )
    runtime_metadata_version: Optional[int] = Field(
        description="Conversation runtime metadata version used by this run",
        default=None,
    )
    context_input: Optional[Any] = Field(
        description="Immutable run-scoped context snapshot supplied by the application boundary.",
        default=None,
    )
    capacity_snapshot: Optional[Dict[str, Any]] = Field(
        description="Resolved model capacity snapshot fields for request monitoring",
        default=None,
    )
    context_budget_snapshot: Optional[ContextBudgetSnapshot] = Field(
        description="Resolved canonical W2 context budget snapshot for request execution",
        default=None,
    )
    enable_planning: bool = Field(description="Whether to enable the planning phase before execution", default=False)
    redis_client: Optional[Any] = Field(
        description="Legacy injected Redis client. "
        "Product plan persistence is owned by the backend local tool context.",
        default=None,
    )
    sandbox_config: Optional[Any] = Field(
        description=(
            "Resolved SandboxConfig for sandbox isolation.  "
            "Populated by the backend service layer from AgentConfig.sandbox_policy "
            "and NEXENT_SANDBOX_* environment variables.  "
            "When None the SDK uses LocalPythonExecutor (backwards-compatible)."
        ),
        default=None,
    )
    tool_fastpath_enabled: bool = Field(
        description="Enable restricted official-tool actions before ordinary Docker initialization.",
        default=True,
    )
    tool_fastpath_allowed_tools: Optional[List[str]] = Field(
        description="Deployment-approved official implementation IDs for local fast-path actions.",
        default=None,
    )
    minio_client: Optional[Any] = Field(
        description=(
            "MinIO client for syncing sandbox output files to object storage.  "
            "Required when sandbox_config.auto_sync_outputs is True."
        ),
        default=None,
    )
    workspace_path: Optional[str] = Field(
        description="Run-scoped local workspace used for uploaded inputs and generated outputs.",
        default=None,
    )
    workspace_run_id: Optional[str] = Field(
        description="Opaque run identifier used to isolate workspace files and object keys.",
        default=None,
    )
    tenant_id: Optional[str] = Field(
        description="Tenant id used for run-scoped file isolation.",
        default=None,
    )
    minio_files: Optional[List[Dict[str, Any]]] = Field(
        description="Authorized files uploaded with the current run request.",
        default=None,
    )
    monitoring_mcp_servers: Optional[List[Dict[str, Any]]] = Field(
        description="Per-run MCP server identity catalog resolved by preparation for monitoring facts.",
        default=None,
    )

    class Config:
        arbitrary_types_allowed = True
