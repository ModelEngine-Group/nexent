# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Input, output, and error contracts shared by Creator resource tools."""

import unicodedata
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from contracts.nl2agent_resources import MAX_REQUIREMENTS

MAX_RESOURCE_REQUIREMENTS_PER_SEARCH = MAX_REQUIREMENTS


class ResourceRequirement(BaseModel):
    """One capability requirement shared by the phase-two search tools."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    requirement_id: str = Field(min_length=1, max_length=100)
    query: str = Field(min_length=1, max_length=500)
    resource_name_hint: str | None = Field(default=None, max_length=200)
    search_terms: list[str] = Field(default_factory=list, max_length=8)

    @model_validator(mode="after")
    def validate_search_terms(self) -> "ResourceRequirement":
        normalized = [
            unicodedata.normalize("NFKC", term).casefold().strip()
            for term in self.search_terms
        ]
        if any(not term for term in normalized) or len(normalized) != len(set(normalized)):
            raise ValueError("search_terms must be non-empty and unique")
        return self


class ResourceCandidate(BaseModel):
    """Frozen common output boundary for resource discovery."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    candidate_ref: str = Field(min_length=1)
    resource_type: Literal["tool", "skill", "mcp_server"]
    source: Literal[
        "LOCAL_TOOL",
        "MCP_TOOL",
        "INSTALLED_SKILL",
        "NEXENT_OFFICIAL_SKILL",
        "TENANT_SKILL_REPOSITORY",
        "TENANT_MCP_REPOSITORY",
    ]
    name: str = Field(min_length=1)
    description: str = ""
    requirement_ids: list[str] = Field(min_length=1)
    score: float = Field(ge=0, le=1)
    knowledge_queries: list[str] = Field(default_factory=list, max_length=32)

    @model_validator(mode="after")
    def validate_requirement_ids(self) -> "ResourceCandidate":
        if len(self.requirement_ids) != len(set(self.requirement_ids)):
            raise ValueError("requirement_ids must be unique")
        return self


class SearchInstalledResourcesInput(BaseModel):
    """Frozen input for installed Tool/Skill discovery (implemented in PR2)."""

    model_config = ConfigDict(extra="forbid")
    requirements: list[ResourceRequirement] = Field(
        min_length=1, max_length=MAX_RESOURCE_REQUIREMENTS_PER_SEARCH
    )

    @model_validator(mode="after")
    def validate_requirement_ids(self) -> "SearchInstalledResourcesInput":
        requirement_ids = [item.requirement_id for item in self.requirements]
        if len(requirement_ids) != len(set(requirement_ids)):
            raise ValueError("requirement_id values must be unique")
        return self


class SearchUninstalledResourcesInput(BaseModel):
    """Frozen input for tenant-visible installable resource discovery."""

    model_config = ConfigDict(extra="forbid")
    requirements: list[ResourceRequirement] = Field(
        min_length=1, max_length=MAX_RESOURCE_REQUIREMENTS_PER_SEARCH
    )
    exclude_refs: list[str] = Field(default_factory=list, max_length=100)

    @model_validator(mode="after")
    def validate_identifiers(self) -> "SearchUninstalledResourcesInput":
        requirement_ids = [item.requirement_id for item in self.requirements]
        if len(requirement_ids) != len(set(requirement_ids)):
            raise ValueError("requirement_id values must be unique")
        if (
            len(self.exclude_refs) != len(set(self.exclude_refs))
            or any(not ref.strip() for ref in self.exclude_refs)
        ):
            raise ValueError("exclude_refs must be non-empty and unique")
        return self


class ResourceSearchOutput(BaseModel):
    """Frozen successful output shared by both resource search tools."""

    model_config = ConfigDict(extra="forbid")
    status: Literal["success"] = "success"
    candidates: list[ResourceCandidate]
    uncovered_requirement_ids: list[str]


class RecommendResourcesInput(BaseModel):
    """Frozen input for resolving selected candidates into card data (PR2)."""

    model_config = ConfigDict(extra="forbid")
    candidates: list[ResourceCandidate] = Field(min_length=1, max_length=12)
    recommended_refs: list[str] = Field(default_factory=list, max_length=12)

    @model_validator(mode="after")
    def validate_refs(self) -> "RecommendResourcesInput":
        candidate_refs = [candidate.candidate_ref for candidate in self.candidates]
        if len(candidate_refs) != len(set(candidate_refs)):
            raise ValueError("candidate_ref values must be unique")
        if len(self.recommended_refs) != len(set(self.recommended_refs)):
            raise ValueError("recommended_refs must be unique")
        if not set(self.recommended_refs).issubset(candidate_refs):
            raise ValueError("recommended_refs must be a subset of candidates")
        return self


class ResourceInstallationOption(BaseModel):
    """One verified installation path for an installable resource."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    option_id: str = Field(min_length=1)
    label: str = Field(min_length=1)
    form_kind: Literal[
        "SKILL_CONFIG",
        "MCP_REMOTE",
        "MCP_CONTAINER",
    ]
    config: dict[str, Any] | list[dict[str, Any]]


class KnowledgeBaseRecommendation(BaseModel):
    """Canonical authorized knowledge metadata and its provider binding value."""

    model_config = ConfigDict(extra="forbid")
    id: str
    binding_value: str
    name: str
    score: float = Field(ge=0, le=1)


class RecommendedResource(BaseModel):
    """Frozen card-facing resource detail boundary (implemented in PR2)."""

    model_config = ConfigDict(extra="forbid")
    candidate: ResourceCandidate
    recommendation: Literal["recommended", "optional"]
    is_bound: bool = False
    knowledge_recommendations: list[KnowledgeBaseRecommendation] = Field(default_factory=list)
    knowledge_bound_values: list[str] = Field(default_factory=list)
    form_kind: Literal[
        "TOOL_CONFIG",
        "SKILL_CONFIG",
        "MCP_REMOTE",
        "MCP_CONTAINER",
    ]
    config: dict[str, Any] | list[dict[str, Any]]
    installation_options: list[ResourceInstallationOption] = Field(
        default_factory=list
    )
    default_option_id: str | None = None

    @model_validator(mode="after")
    def validate_installation_options(self) -> "RecommendedResource":
        option_ids = [option.option_id for option in self.installation_options]
        if len(option_ids) != len(set(option_ids)):
            raise ValueError("installation option IDs must be unique")
        if self.installation_options:
            if self.default_option_id not in set(option_ids):
                raise ValueError("default_option_id must reference an option")
        elif self.default_option_id is not None:
            raise ValueError("default_option_id requires installation options")
        return self


class RecommendResourcesOutput(BaseModel):
    """Frozen successful recommend-resources output (implemented in PR2)."""

    model_config = ConfigDict(extra="forbid")
    status: Literal["success"] = "success"
    resources: list[RecommendedResource]


class ResourceToolError(BaseModel):
    """Stable non-sensitive error shared by PR2 resource tools."""

    model_config = ConfigDict(extra="forbid")
    status: Literal["error"] = "error"
    code: Literal[
        "invalid_requirements",
        "requirements_limit_exceeded",
        "resource_search_failed",
        "invalid_candidates",
        "resource_not_found",
        "resource_not_visible",
        "resource_resolution_failed",
        "agent_context_mismatch",
        "agent_not_found",
        "agent_not_draft",
        "agent_deleted",
        "agent_read_only",
        "unauthorized",
    ]
    retryable: bool
    candidates: list[ResourceCandidate] = Field(default_factory=list)
    resources: list[RecommendedResource] = Field(default_factory=list)
    uncovered_requirement_ids: list[str] = Field(default_factory=list)


def _dump_resource_tool_error(
    code: str,
    *,
    retryable: bool,
) -> dict[str, Any]:
    return ResourceToolError(
        code=code,
        retryable=retryable,
    ).model_dump(mode="json")


def _dump_resource_search_input_error(error: ValidationError) -> dict[str, Any]:
    """Report an oversized batch without echoing any submitted requirement text."""
    if any(
        issue["type"] == "too_long" and issue["loc"] == ("requirements",)
        for issue in error.errors(include_input=False)
    ):
        return {
            **_dump_resource_tool_error("requirements_limit_exceeded", retryable=False),
            "max_requirements": MAX_RESOURCE_REQUIREMENTS_PER_SEARCH,
        }
    return _dump_resource_tool_error("invalid_requirements", retryable=False)
