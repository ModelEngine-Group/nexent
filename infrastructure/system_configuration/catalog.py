# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Frozen catalog and immutable snapshots for managed system settings."""

import math
from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Literal

ConfigValue = int | float | bool
ConfigKind = Literal["integer", "number", "boolean"]


class ConfigurationValidationError(ValueError):
    """Reject unknown, missing or invalid managed configuration values."""


@dataclass(frozen=True)
class ConfigurationDefinition:
    key: str
    kind: ConfigKind
    group: str
    default: ConfigValue
    effect_key: str
    unit_key: str | None = None
    recommendation_rule: str | None = None
    minimum: int | float | None = None
    maximum: int | float | None = None

    @property
    def label_key(self) -> str:
        return f"systemConfig.param.{self.key}.label"

    @property
    def description_key(self) -> str:
        return f"systemConfig.param.{self.key}.desc"


@dataclass(frozen=True)
class SystemConfigurationSnapshot:
    values: Mapping[str, ConfigValue]

    def __post_init__(self) -> None:
        object.__setattr__(self, "values", MappingProxyType(dict(self.values)))

    def get(self, key: str) -> ConfigValue:
        return self.values[key]

    def to_dict(self) -> dict[str, ConfigValue]:
        return dict(self.values)


def _integer(
    key: str,
    group: str,
    default: int,
    effect_key: str,
    unit_key: str,
    *,
    minimum: int | None = None,
    maximum: int | None = None,
) -> ConfigurationDefinition:
    return ConfigurationDefinition(
        key,
        "integer",
        group,
        default,
        effect_key,
        unit_key,
        minimum=minimum,
        maximum=maximum,
    )


def _number(
    key: str,
    default: float,
    effect_key: str,
    *,
    group: str = "runtime",
    unit_key: str | None = "systemConfig.unit.second",
    minimum: float | None = None,
    maximum: float | None = None,
) -> ConfigurationDefinition:
    return ConfigurationDefinition(
        key,
        "number",
        group,
        default,
        effect_key,
        unit_key,
        minimum=minimum,
        maximum=maximum,
    )


class SystemConfigurationCatalog:
    def __init__(self, definitions: tuple[ConfigurationDefinition, ...]) -> None:
        self.definitions = definitions
        self._by_key = {item.key: item for item in definitions}
        self.defaults = MappingProxyType(
            {item.key: item.default for item in definitions}
        )

    def definition(self, key: str) -> ConfigurationDefinition:
        try:
            return self._by_key[key]
        except KeyError as exc:
            raise ConfigurationValidationError(
                f"Unmanaged configuration key: {key}"
            ) from exc

    def validate_value(self, key: str, value: ConfigValue) -> ConfigValue:
        """Validate one managed value on its own, without a whole snapshot."""
        return self._validate_value(self.definition(key), value)

    def validate_cross_field(self, values: Mapping[str, ConfigValue]) -> None:
        """Validate rules that span more than one managed value."""
        if (
            "MMR_CANDIDATE_TOP_K" in values
            and "MMR_FINAL_TOP_K" in values
            and values["MMR_FINAL_TOP_K"] > values["MMR_CANDIDATE_TOP_K"]
        ):
            raise ConfigurationValidationError(
                "MMR_FINAL_TOP_K must not exceed MMR_CANDIDATE_TOP_K"
            )

    def build_snapshot(
        self, values: Mapping[str, ConfigValue]
    ) -> SystemConfigurationSnapshot:
        expected = set(self._by_key)
        actual = set(values)
        missing = sorted(expected - actual)
        unknown = sorted(actual - expected)
        if missing:
            raise ConfigurationValidationError(
                f"Missing required configuration keys: {', '.join(missing)}"
            )
        if unknown:
            raise ConfigurationValidationError(
                f"Unmanaged configuration keys: {', '.join(unknown)}"
            )
        validated = {
            key: self._validate_value(self._by_key[key], value)
            for key, value in values.items()
        }
        self.validate_cross_field(validated)
        return SystemConfigurationSnapshot(validated)

    def validate_changes(
        self,
        current: Mapping[str, ConfigValue],
        changes: Mapping[str, ConfigValue],
    ) -> SystemConfigurationSnapshot:
        for key in changes:
            self.definition(key)
        return self.build_snapshot({**current, **changes})

    @staticmethod
    def _validate_value(
        definition: ConfigurationDefinition, value: ConfigValue
    ) -> ConfigValue:
        if definition.kind == "boolean":
            if type(value) is not bool:
                raise ConfigurationValidationError(
                    f"{definition.key} must be a boolean"
                )
            return value
        if definition.kind == "integer":
            minimum = 1 if definition.minimum is None else definition.minimum
            if type(value) is not int or value < minimum:
                raise ConfigurationValidationError(
                    f"{definition.key} must be an integer greater than or equal to {minimum}"
                )
            if definition.maximum is not None and value > definition.maximum:
                raise ConfigurationValidationError(
                    f"{definition.key} must be at most {definition.maximum}"
                )
            return value
        if type(value) not in (int, float) or not math.isfinite(value):
            raise ConfigurationValidationError(
                f"{definition.key} must be a finite positive number"
            )
        if definition.minimum is None:
            if value <= 0:
                raise ConfigurationValidationError(
                    f"{definition.key} must be a finite positive number"
                )
        elif value < definition.minimum:
            raise ConfigurationValidationError(
                f"{definition.key} must be at least {definition.minimum}"
            )
        if definition.maximum is not None and value > definition.maximum:
            raise ConfigurationValidationError(
                f"{definition.key} must be at most {definition.maximum}"
            )
        return value


DEFAULT_CATALOG = SystemConfigurationCatalog(
    (
        _integer(
            "MAX_TENANT_COUNT",
            "tenant",
            100,
            "systemConfig.effect.createTenant",
            "systemConfig.unit.tenant",
        ),
        _integer(
            "MAX_USERS_PER_TENANT",
            "tenant",
            10000,
            "systemConfig.effect.createUser",
            "systemConfig.unit.user",
        ),
        _integer(
            "MAX_GROUPS_PER_TENANT",
            "tenant",
            1000,
            "systemConfig.effect.createGroup",
            "systemConfig.unit.group",
        ),
        _integer(
            "MAX_GROUP_MEMBERS",
            "tenant",
            1000,
            "systemConfig.effect.addGroupMember",
            "systemConfig.unit.user",
        ),
        _integer(
            "MAX_ADMINS_PER_TENANT",
            "tenant",
            1000,
            "systemConfig.effect.roleChange",
            "systemConfig.unit.person",
        ),
        _integer(
            "MAX_KNOWLEDGE_BASES_PER_TENANT",
            "capacity",
            10000,
            "systemConfig.effect.createKnowledge",
            "systemConfig.unit.kb",
        ),
        _integer(
            "MAX_KNOWLEDGE_BASES_PER_USER",
            "capacity",
            10,
            "systemConfig.effect.createKnowledge",
            "systemConfig.unit.kb",
        ),
        _integer(
            "MAX_PRIVILEGED_KNOWLEDGE_BASES_PER_USER",
            "capacity",
            1000,
            "systemConfig.effect.createKnowledge",
            "systemConfig.unit.kb",
        ),
        _integer(
            "MAX_KNOWLEDGE_FILE_SIZE_MB",
            "upload",
            100,
            "systemConfig.effect.nextUpload",
            "systemConfig.unit.mb",
        ),
        _integer(
            "MAX_CONVERSATION_TURNS",
            "capacity",
            100,
            "systemConfig.effect.nextTurn",
            "systemConfig.unit.turn",
        ),
        _integer(
            "MAX_CONVERSATIONS_PER_USER",
            "capacity",
            1000,
            "systemConfig.effect.createConversation",
            "systemConfig.unit.conversation",
        ),
        _integer(
            "MAX_MCP_SERVICES_PER_TENANT",
            "capacity",
            1000,
            "systemConfig.effect.createMcp",
            "systemConfig.unit.service",
        ),
        _number(
            "MCP_REQUEST_TIMEOUT_SECONDS", 10, "systemConfig.effect.nextMcpConnect"
        ),
        _integer(
            "MAX_EVALUATION_SET_FILE_SIZE_MB",
            "upload",
            20,
            "systemConfig.effect.nextUpload",
            "systemConfig.unit.mb",
        ),
        _number(
            "RUNTIME_MCP_TOOL_TIMEOUT_SECONDS", 60, "systemConfig.effect.nextToolCall"
        ),
        _number(
            "RUNTIME_PARALLEL_EXECUTOR_TIMEOUT_SECONDS",
            120,
            "systemConfig.effect.nextRun",
        ),
        ConfigurationDefinition(
            "LLM_INCLUDE_LOGPROBS",
            "boolean",
            "runtime",
            False,
            "systemConfig.effect.nextModelBinding",
        ),
        _integer(
            "MAX_SKILLS_PER_TENANT",
            "capacity",
            1000,
            "systemConfig.effect.createSkill",
            "systemConfig.unit.skill",
        ),
        _integer(
            "MAX_SKILL_UPLOAD_SIZE_MB",
            "upload",
            10,
            "systemConfig.effect.nextUpload",
            "systemConfig.unit.mb",
        ),
        _integer(
            "AGENT_AUTOMATION_POLL_INTERVAL_SECONDS",
            "scheduler",
            5,
            "systemConfig.effect.nextSchedulerCycle",
            "systemConfig.unit.second",
            minimum=1,
            maximum=60,
        ),
        _integer(
            "AGENT_AUTOMATION_MAX_CONCURRENT_RUNS",
            "scheduler",
            2,
            "systemConfig.effect.nextSchedulerCycle",
            "systemConfig.unit.task",
            minimum=1,
            maximum=16,
        ),
        _integer(
            "AGENT_AUTOMATION_LEASE_SECONDS",
            "scheduler",
            120,
            "systemConfig.effect.nextSchedulerCycle",
            "systemConfig.unit.second",
            minimum=30,
            maximum=3600,
        ),
        _integer(
            "AGENT_AUTOMATION_SHUTDOWN_GRACE_SECONDS",
            "scheduler",
            30,
            "systemConfig.effect.nextSchedulerCycle",
            "systemConfig.unit.second",
            minimum=5,
            maximum=300,
        ),
        _number(
            "DREAMING_SCHEDULER_POLL_SECONDS",
            5.0,
            "systemConfig.effect.nextSchedulerCycle",
            group="scheduler",
            minimum=1.0,
            maximum=60.0,
        ),
        _number(
            "DREAMING_SCHEDULER_LEASE_SECONDS",
            120.0,
            "systemConfig.effect.nextSchedulerCycle",
            group="scheduler",
            minimum=30.0,
            maximum=3600.0,
        ),
        _integer(
            "DREAMING_SCHEDULER_MAX_CONCURRENCY",
            "scheduler",
            1,
            "systemConfig.effect.nextSchedulerCycle",
            "systemConfig.unit.task",
            minimum=1,
            maximum=8,
        ),
        _integer(
            "AGENT_AUTOMATION_DEFAULT_TIMEOUT_SECONDS",
            "scheduler",
            1800,
            "systemConfig.effect.nextAutomationTask",
            "systemConfig.unit.second",
            minimum=60,
            maximum=7200,
        ),
        _integer(
            "AGENT_AUTOMATION_MIN_INTERVAL_SECONDS",
            "scheduler",
            5,
            "systemConfig.effect.nextAutomationValidation",
            "systemConfig.unit.second",
            minimum=1,
            maximum=3600,
        ),
        _number(
            "DOCUMENT_DELETE_DRAIN_TIMEOUT_S",
            30.0,
            "systemConfig.effect.nextDocumentDelete",
            group="document",
            minimum=1.0,
            maximum=300.0,
        ),
        _number(
            "DOCUMENT_DELETE_RETRY_INTERVAL_S",
            2.0,
            "systemConfig.effect.nextDocumentDelete",
            group="document",
            minimum=0.2,
            maximum=60.0,
        ),
        _integer(
            "NORTHBOUND_IDEMPOTENCY_TTL_SECONDS",
            "northbound",
            600,
            "systemConfig.effect.nextNorthboundRequest",
            "systemConfig.unit.second",
            minimum=60,
            maximum=86400,
        ),
        _number(
            "MMR_LAMBDA",
            0.7,
            "systemConfig.effect.nextMemoryRetrieval",
            group="memory",
            unit_key=None,
            minimum=0.0,
            maximum=1.0,
        ),
        _integer(
            "MMR_CANDIDATE_TOP_K",
            "memory",
            10,
            "systemConfig.effect.nextMemoryRetrieval",
            "systemConfig.unit.item",
            minimum=1,
            maximum=200,
        ),
        _integer(
            "MMR_FINAL_TOP_K",
            "memory",
            5,
            "systemConfig.effect.nextMemoryRetrieval",
            "systemConfig.unit.item",
            minimum=1,
            maximum=200,
        ),
        _number(
            "MMR_DUPLICATE_THRESHOLD",
            0.92,
            "systemConfig.effect.nextMemoryRetrieval",
            group="memory",
            unit_key=None,
            minimum=0.0,
            maximum=1.0,
        ),
        _integer(
            "MEMORY_TOKEN_BUDGET",
            "memory",
            2000,
            "systemConfig.effect.nextMemoryRetrieval",
            "systemConfig.unit.token",
            minimum=100,
            maximum=16000,
        ),
        _integer(
            "RECENCY_HALF_LIFE_DAYS",
            "memory",
            14,
            "systemConfig.effect.nextDreamingRun",
            "systemConfig.unit.day",
            minimum=1,
            maximum=365,
        ),
        _integer(
            "DREAMING_MAX_AGE_DAYS",
            "memory",
            30,
            "systemConfig.effect.nextDreamingRun",
            "systemConfig.unit.day",
            minimum=1,
            maximum=365,
        ),
        _number(
            "DREAMING_SUMMARIZATION_BACKOFF_BASE_SECONDS",
            1.0,
            "systemConfig.effect.nextDreamingRetry",
            group="memory",
            minimum=0.1,
            maximum=30.0,
        ),
        ConfigurationDefinition(
            "HIDE_HOME_PAGE",
            "boolean",
            "visibility",
            True,
            "systemConfig.effect.nextTenantConfigRequest",
        ),
        ConfigurationDefinition(
            "TAG_DOCUMENT_PROJECTION_ENABLED",
            "boolean",
            "visibility",
            True,
            "systemConfig.effect.nextTagChange",
        ),
        _number(
            "A2A_AGENT_INVOCATION_TIMEOUT_SECONDS",
            900.0,
            "systemConfig.effect.nextA2ACall",
            group="integration",
            minimum=10.0,
            maximum=3600.0,
        ),
    )
)
