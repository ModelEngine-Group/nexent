# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Validated retention bounds for trajectory storage."""

from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt

MAX_TRAJECTORY_CLEANUP_DAYS = 365


class CleanupPolicy(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: StrictBool
    retention_days: StrictInt = Field(ge=1, le=MAX_TRAJECTORY_CLEANUP_DAYS)
