# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Validation contracts for administrator trajectory queries."""

from datetime import UTC, datetime
from typing import Annotated, Literal

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StrictInt,
    field_validator,
    model_validator,
)

from nexent.monitor.trajectory.policy import CleanupPolicy, MAX_TRAJECTORY_CLEANUP_DAYS
ModelName = Annotated[str, Field(max_length=200)]
RecordStatus = Literal["success", "error", "cancelled", "not_captured", "expired", "unarchived"]


def filter_values(value: str | list[str] | None) -> list[str]:
    """Accept a legacy scalar or repeated query parameters without splitting model names."""
    if isinstance(value, str):
        return [value] if value else []
    return value or []


class RecordsQuery(BaseModel):
    model_config = ConfigDict(extra="forbid")
    view: Literal["execution", "conversation"] = "execution"
    tenant_id: str | None = Field(None, min_length=1, max_length=128)
    target_user_id: str | None = Field(None, min_length=1, max_length=128)
    agent_id: str | None = None
    conversation_id: str | None = None
    model: ModelName | list[ModelName] | None = None
    status: RecordStatus | list[RecordStatus] | None = None
    started_from: str | None = None
    started_to: str | None = None
    id_query: str = Field("", max_length=200)
    conversation_query: str | None = Field(None, max_length=200)
    include_replies: bool = False
    include_legacy_feedback: bool = False
    agent_version_no: int | None = Field(None, ge=0)
    reply_status: Literal["success", "error", "cancelled", "partial"] | None = None
    opinion: Literal["Y", "N", "none"] | None = None
    has_comment: bool | None = None
    reply_started_from: str | None = None
    reply_started_to: str | None = None
    sort_by: Literal["started_at", "duration_ms", "total_tokens"] = "started_at"
    sort_order: Literal["asc", "desc"] = "desc"
    page: int = Field(1, ge=1, le=1_000_000)
    page_size: int = Field(10, ge=1, le=100)
    facet: Literal["tenants", "users", "agents", "conversations", "models"] | None = None
    search: str = Field("", max_length=200)
    cursor: str | None = Field(None, max_length=8192)
    limit: int = Field(20, ge=1, le=100)

    @field_validator("model", "status")
    @classmethod
    def unique_selections(cls, value):
        if isinstance(value, list):
            return list(dict.fromkeys(item for item in value if item)) or None
        return value or None

    @field_validator("agent_id", "conversation_id")
    @classmethod
    def validate_id(cls, value):
        if value is not None:
            from nexent.monitor.trajectory.store import business_id

            business_id(value)
        return value

    @field_validator("started_from", "started_to", "reply_started_from", "reply_started_to")
    @classmethod
    def validate_time(cls, value):
        if value is None:
            return value
        parsed = datetime.fromisoformat(value)
        if parsed.tzinfo is None:
            raise ValueError("Time must include a timezone")
        return parsed.astimezone(UTC).isoformat().replace("+00:00", "Z")

    @field_validator("conversation_query")
    @classmethod
    def normalize_conversation_query(cls, value):
        return (value or "").strip() or None

    @field_validator("id_query")
    @classmethod
    def normalize_search(cls, value):
        return value.strip().casefold()

    @model_validator(mode="after")
    def validate_range(self):
        reply_fields = (self.agent_version_no, self.reply_status, self.opinion, self.has_comment,
                        self.reply_started_from, self.reply_started_to)
        if self.include_legacy_feedback and not self.include_replies:
            raise ValueError("Historical feedback requires reply details")
        if self.include_replies and (self.view != "conversation" or self.facet):
            raise ValueError("Reply details require the conversation list")
        if not self.include_replies and any(value is not None for value in reply_fields):
            raise ValueError("Reply filters require include_replies")
        if self.agent_version_no is not None and not self.agent_id:
            raise ValueError("An execution version belongs to one root agent")
        if (self.reply_started_from and self.reply_started_to
                and datetime.fromisoformat(self.reply_started_from) > datetime.fromisoformat(self.reply_started_to)):
            raise ValueError("Reply start must not exceed end")
        if self.view != "conversation" and not {"not_captured", "expired"}.isdisjoint(filter_values(self.status)):
            raise ValueError("Availability filters require the conversation view")
        if (
            self.started_from
            and self.started_to
            and datetime.fromisoformat(self.started_from) > datetime.fromisoformat(self.started_to)
        ):
            raise ValueError("Start must not exceed end")
        return self

    @property
    def filters(self):
        return self.model_dump(
            include={
                "tenant_id",
                "target_user_id",
                "agent_id",
                "conversation_id",
                "model",
                "status",
                "started_from",
                "started_to",
                "id_query",
                "conversation_query",
                *(("include_legacy_feedback",) if self.include_legacy_feedback else ()),
                *(("include_replies", "agent_version_no", "reply_status", "opinion", "has_comment",
                   "reply_started_from", "reply_started_to") if self.include_replies else ()),
            },
            exclude_none=True,
        )


class StepSearchQuery(BaseModel):
    """A bounded interval and exact operation; the authenticated tenant is authoritative."""

    model_config = ConfigDict(extra="forbid")
    tenant_id: str | None = Field(None, min_length=1, max_length=100)
    agent_id: str
    agent_version_no: StrictInt | None = Field(None, ge=0, le=2147483647)
    tool_name: str = Field(min_length=1, max_length=256)
    started_from: AwareDatetime
    started_to: AwareDatetime
    behavior: Literal["all", "rejected", "failed", "recovered", "repeated"] = "all"
    page_size: StrictInt = Field(20, ge=1, le=100)
    cursor: str | None = Field(None, min_length=1, max_length=128)
    snapshot_id: str | None = Field(None, min_length=1, max_length=128)

    @field_validator("agent_id")
    @classmethod
    def validate_agent(cls, value):
        from nexent.monitor.trajectory.store import business_id

        return business_id(value)

    @field_validator("tool_name")
    @classmethod
    def validate_tool(cls, value):
        if not value.strip() or not value.isprintable():
            raise ValueError("Invalid tool name")
        return value

    @model_validator(mode="after")
    def validate_window(self):
        self.started_from = self.started_from.astimezone(UTC)
        self.started_to = self.started_to.astimezone(UTC)
        if self.started_from >= self.started_to or (self.cursor and self.snapshot_id):
            raise ValueError("Invalid interval or conflicting references")
        return self


class CleanupScheduleRequest(CleanupPolicy):
    tenant_id: str | None = Field(None, min_length=1, max_length=128)
    all_tenants: StrictBool = False

    @model_validator(mode="after")
    def validate_scope(self):
        if self.all_tenants and self.tenant_id is not None:
            raise ValueError("Choose a tenant or all tenants")
        return self


class CleanupRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    before_days: StrictInt = Field(ge=1, le=MAX_TRAJECTORY_CLEANUP_DAYS)
    cursor: str | None = Field(None, max_length=8192)
    tenant_id: str | None = Field(None, min_length=1, max_length=128)


def trajectory_storage_enabled(config):
    return (
        config.LOCAL_FILE_MONITORING_ENABLED
        or config.TRAJECTORY_READ_ENABLED
        or config.MONITORING_PROVIDER == "local_file"
    )
