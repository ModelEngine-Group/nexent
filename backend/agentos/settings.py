# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Generation and tool settings carried across the API boundary."""

from typing import Any, Dict, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, StrictInt


class WorkbenchGenerationConfig(BaseModel):
    """Provider-neutral generation settings persisted with the conversation."""

    model_config = ConfigDict(extra="forbid")

    deep_thinking: bool = False
    thinking_effort: Literal[
        "auto", "none", "minimal", "low", "medium", "high", "xhigh", "max"
    ] = "low"
    reasoning_budget_tokens: Optional[StrictInt] = Field(default=None, ge=0)
    temperature: Optional[float] = Field(
        default=None, ge=0, le=2, strict=True, allow_inf_nan=False
    )
    top_p: Optional[float] = Field(
        default=None, ge=0, le=1, strict=True, allow_inf_nan=False
    )
    requested_output_tokens: Optional[int] = Field(default=None, gt=0)


class AgentToolParamsRequest(BaseModel):
    """Request-scoped tool parameter overrides for a single agent."""

    tools: Dict[str, Dict[str, Any]] = Field(
        default_factory=dict,
        description="Mapping from tool identifier to request-scoped override params",
    )


class ToolParamsRequest(BaseModel):
    """Request-scoped tool parameter overrides for main and managed agents."""

    agents: Dict[str, AgentToolParamsRequest] = Field(
        default_factory=dict,
        description="Mapping from agent identifier to tool parameter overrides",
    )
