# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Signed Runtime operations for Docker-hosted Agent versions."""

from hashlib import sha256
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, PositiveInt, model_validator

HostedId = Annotated[str, Field(pattern=r"^[0-9a-f]{32}$")]
HEALTH_QUERY_LIMIT = 100


class HostedHealthQuery(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    agent_id: PositiveInt
    deployment_ids: list[HostedId] = Field(min_length=1, max_length=HEALTH_QUERY_LIMIT)


class HostedHealthObservation(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    health: Literal["ready", "unavailable", "stopped", "unknown"] = "unknown"
    checked_at: str | None = None
    verified_contract_version: Literal["v1"] | None = None
    session_count: int | None = Field(default=None, ge=0)


class HostedHealthResult(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    items: dict[HostedId, HostedHealthObservation]


class HostedDeploymentSpec(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    deployment_id: HostedId
    agent_id: PositiveInt
    artifact_id: HostedId
    object_key: str = Field(min_length=1, max_length=256)
    image_id: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    archive_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    resource_profile: Literal["small", "medium"] = "small"
    model_id: PositiveInt | None = None
    workspace_policy: Literal["isolated"] = "isolated"
    version_no: int = Field(default=0, ge=0)

    def verify_artifact_owner(self, tenant_id: str) -> None:
        tenant_key = sha256(tenant_id.encode()).hexdigest()
        if self.object_key != f"hosted-agents/{tenant_key}/{self.artifact_id}.tar":
            raise PermissionError("Hosted artifact does not belong to this tenant")


class HostedDeploymentCommand(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    operation_id: HostedId
    action: Literal["prepare", "start", "stop", "test", "status", "test_events", "test_stop", "purge", "reclaim_image"]
    deployment: HostedDeploymentSpec
    prompt: str | None = Field(default=None, min_length=1, max_length=65536)
    after_seq: int = Field(default=0, ge=0)

    @model_validator(mode="after")
    def validate_action(self):
        if self.action == "test" and not (self.prompt or "").strip():
            raise ValueError("A hosted test requires a prompt")
        return self
