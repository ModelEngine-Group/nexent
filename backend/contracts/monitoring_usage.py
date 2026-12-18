# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Trusted origin metadata for model usage carried by internal execution inputs."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


UsageOrigin = Literal["interactive", "scheduled_task", "api_key", "system", "unknown"]


class PreparedTokenOrigin(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    source: UsageOrigin
    source_id: str | None = Field(default=None, min_length=1, max_length=128)
