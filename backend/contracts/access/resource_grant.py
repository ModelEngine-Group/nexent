# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Request shape of the ``grant`` field shared by resource create and update requests."""

from __future__ import annotations

from typing import List, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class ResourceGrantItem(BaseModel):
    """One group and its requested action for a resource."""

    model_config = ConfigDict(extra="forbid")

    group_id: int = Field(strict=True, gt=0)
    # The grant service handles unsupported action codes when replacing grants.
    action: str = Field(min_length=1)


class ResourceGrantRequest(BaseModel):
    """Explicit grants of one resource. An empty list removes every group grant."""

    model_config = ConfigDict(extra="forbid")

    scope: Literal["groups", "all"]
    items: List[ResourceGrantItem]

    @field_validator("items")
    @classmethod
    def require_distinct_groups(cls, items: List[ResourceGrantItem]) -> List[ResourceGrantItem]:
        if len({item.group_id for item in items}) != len(items):
            raise ValueError("group_id must be unique within a resource grant")
        return items

    @model_validator(mode="after")
    def validate_scope(self):
        if self.scope == "all" and self.items:
            raise ValueError("A tenant-wide grant cannot contain group entries")
        return self


class GroupGrantRequest(ResourceGrantRequest):
    """AIDP knowledge bases support only explicit groups."""

    scope: Literal["groups"]


class ModelGrantItem(ResourceGrantItem):
    action: Literal["use"]


class ModelGrantRequest(BaseModel):
    """Model use may be granted to the whole tenant or to direct groups."""

    model_config = ConfigDict(extra="forbid")

    scope: Literal["all", "groups"]
    items: list[ModelGrantItem]

    @model_validator(mode="after")
    def validate_items(self):
        if self.scope == "all" and self.items:
            raise ValueError("An everyone grant cannot contain group entries")
        if len({item.group_id for item in self.items}) != len(self.items):
            raise ValueError("group_id must be unique within a model grant")
        return self
