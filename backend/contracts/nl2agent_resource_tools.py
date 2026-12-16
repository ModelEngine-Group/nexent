# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Input, output, and error contracts shared by Creator resource tools."""

import json
import unicodedata
from typing import Any, Literal

from contracts.nl2agent_resources import MAX_REQUIREMENTS
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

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
    email_operations: list[Literal["get_email", "send_email"]] = Field(default_factory=list, max_length=2,
                                                                      exclude_if=lambda value: not value)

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


MAX_REQUIREMENT_CLARIFICATION_QUESTIONS = 5
NL2A_SUBTYPES = Literal[
    "requirement_clarification",
    "suggested_resource_installation",
    "installed_resource_binding",
]

INSTALLED_RESOURCE_SOURCES = frozenset(
    {"LOCAL_TOOL", "MCP_TOOL", "INSTALLED_SKILL"}
)
UNINSTALLED_RESOURCE_SOURCES = frozenset(
    {
        "NEXENT_OFFICIAL_SKILL",
        "TENANT_SKILL_REPOSITORY",
        "TENANT_MCP_REPOSITORY",
    }
)


class InstalledResourceBindingPayload(BaseModel):
    """Verified NL2A payload for the installed-resource binding card."""

    model_config = ConfigDict(extra="forbid")
    subtype: Literal["installed_resource_binding"] = "installed_resource_binding"
    agent_id: int = Field(gt=0)
    resources: list[RecommendedResource] = Field(max_length=12)

    @model_validator(mode="after")
    def validate_installed_sources(self) -> "InstalledResourceBindingPayload":
        if any(
            resource.candidate.source not in INSTALLED_RESOURCE_SOURCES
            or resource.installation_options
            for resource in self.resources
        ):
            raise ValueError("binding resources must already be installed")
        return self


class SuggestedResourceInstallationPayload(BaseModel):
    """Verified NL2A payload for the per-resource installation card."""

    model_config = ConfigDict(extra="forbid")
    subtype: Literal["suggested_resource_installation"] = (
        "suggested_resource_installation"
    )
    agent_id: int = Field(gt=0)
    resources: list[RecommendedResource] = Field(min_length=1, max_length=12)

    @model_validator(mode="after")
    def validate_installable_sources(
        self,
    ) -> "SuggestedResourceInstallationPayload":
        if any(
            resource.candidate.source not in UNINSTALLED_RESOURCE_SOURCES
            or not resource.installation_options
            for resource in self.resources
        ):
            raise ValueError("installation resources must be installable")
        return self


class RequirementClarificationOption(BaseModel):
    """One selectable answer in a clarification question."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    option_id: str = Field(min_length=1, max_length=100)
    label: str = Field(min_length=1, max_length=300)


class RequirementClarificationQuestion(BaseModel):
    """One schema-driven clarification question rendered by the old frontend."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    question_id: str = Field(min_length=1, max_length=100)
    question_type: Literal["single_choice", "multiple_choice", "text"]
    title: str = Field(min_length=1, max_length=500)
    required: bool = True
    options: list[RequirementClarificationOption] = Field(default_factory=list)
    allow_other: bool = True
    other_input_expanded: bool = True

    @model_validator(mode="before")
    @classmethod
    def apply_question_type_defaults(cls, value: Any) -> Any:
        if isinstance(value, dict) and value.get("question_type") == "text":
            normalized = dict(value)
            normalized.setdefault("allow_other", False)
            normalized.setdefault("other_input_expanded", False)
            return normalized
        return value

    @model_validator(mode="after")
    def validate_options(self) -> "RequirementClarificationQuestion":
        if self.question_type == "text":
            if self.options:
                raise ValueError("text clarification questions cannot have options")
            if self.allow_other or self.other_input_expanded:
                raise ValueError(
                    "text clarification questions cannot allow other answers"
                )
        elif not self.options:
            raise ValueError("choice clarification questions require options")
        elif not self.allow_other or not self.other_input_expanded:
            raise ValueError(
                "choice clarification questions require expanded other input"
            )
        return self


class RequirementClarificationPayload(BaseModel):
    """NL2A payload for the PR1 clarification card."""

    model_config = ConfigDict(extra="forbid")
    subtype: Literal["requirement_clarification"] = "requirement_clarification"
    agent_id: int = Field(gt=0)
    questions: list[RequirementClarificationQuestion] = Field(
        min_length=1,
        max_length=MAX_REQUIREMENT_CLARIFICATION_QUESTIONS,
    )


def _clarification_tool_questions(questions):
    """Convert model shorthand into the canonical option objects sent to the browser."""
    if not isinstance(questions, list):
        return questions
    normalized = []
    for question in questions:
        if not isinstance(question, dict) or not isinstance(question.get("options"), list):
            normalized.append(question)
            continue
        options = question["options"]
        ids = {option["option_id"].strip() for option in options if isinstance(option, dict)
               and isinstance(option.get("option_id"), str)}
        expanded = []
        next_id = 1
        for option in options:
            if isinstance(option, str):
                while f"option-{next_id}" in ids:
                    next_id += 1
                option = {"option_id": f"option-{next_id}", "label": option}
                next_id += 1
            expanded.append(option)
        normalized.append({**question, "options": expanded})
    return normalized


def build_nl2a_wrapper(
    subtype: NL2A_SUBTYPES,
    agent_id: int,
    resource_result: dict[str, Any] | RecommendResourcesOutput | None = None,
    questions: list[RequirementClarificationQuestion] | None = None,
) -> str:
    """Fill the JSON template selected by subtype and return its wrapper."""

    if subtype == "requirement_clarification":
        if questions is None:
            raise ValueError("requirement_clarification requires questions")
        output = RequirementClarificationPayload(
            agent_id=agent_id,
            questions=_clarification_tool_questions(questions),
        ).model_dump(mode="json")
    elif subtype in {
        "suggested_resource_installation",
        "installed_resource_binding",
    }:
        if agent_id is None or resource_result is None:
            raise ValueError(
                f"{subtype} requires agent_id and resource_result"
            )
        verified = RecommendResourcesOutput.model_validate(resource_result)
        if subtype == "installed_resource_binding" and not verified.resources:
            return json.dumps(
                {
                    "status": "success",
                    "subtype": subtype,
                    "agent_id": agent_id,
                    "binding_required": False,
                    "resources": [],
                },
                ensure_ascii=False,
                separators=(",", ":"),
            )
        payload_model = (
            SuggestedResourceInstallationPayload
            if subtype == "suggested_resource_installation"
            else InstalledResourceBindingPayload
        )
        output = payload_model(
            agent_id=agent_id, resources=verified.resources
        ).model_dump(mode="json")
    else:
        raise ValueError(f"unsupported nl2a subtype: {subtype}")

    return _serialize_nl2a_payload(output)


def _serialize_nl2a_payload(output: BaseModel | dict[str, Any]) -> str:
    payload = (
        output.model_dump(mode="json")
        if isinstance(output, BaseModel)
        else output
    )
    serialized = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    return f"<nl2a>\n{serialized}\n</nl2a>\nNL2A payload generated."
