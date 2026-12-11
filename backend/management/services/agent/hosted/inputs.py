# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""User-supplied fields for the hosted Agent management surface."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, PositiveInt, field_validator


class HostedInput(BaseModel):
    model_config = ConfigDict(extra="forbid")


def display_name(value):
    if value is None:
        return None
    name = value.strip()
    if not name or any(ord(char) < 32 for char in name):
        raise ValueError("A nonempty display name is required")
    return name


class DraftInput(HostedInput):
    name: str = Field(min_length=1, max_length=100)
    description: str = Field(default="", max_length=4096)

    _name = field_validator("name")(display_name)


class UploadInput(HostedInput):
    filename: str = Field(min_length=1, max_length=255)
    size_bytes: PositiveInt


class ConfigInput(HostedInput):
    draft_revision: PositiveInt
    artifact_id: str | None = Field(default=None, pattern=r"^[a-f0-9]{32}$")
    resource_profile: Literal["small", "medium"] = "small"
    workspace_policy: Literal["private"] = "private"
    model_id: PositiveInt | None = None
    name: str | None = Field(default=None, max_length=100)
    description: str | None = Field(default=None, max_length=4096)
    group_ids: list[PositiveInt] | None = Field(default=None, max_length=100)
    ingroup_permission: Literal["PRIVATE", "READ_ONLY", "EDIT"] | None = None

    @field_validator("name")
    @classmethod
    def check_name(cls, name):
        return display_name(name)


class ActionInput(HostedInput):
    action: Literal["test", "publish", "rollback", "start", "stop"]
    draft_revision: PositiveInt
    target_version_no: PositiveInt | None = None
    prompt: str | None = Field(default=None, min_length=1, max_length=65536)
    version_name: str | None = Field(default=None, max_length=100)
    release_note: str | None = Field(default=None, max_length=4096)
