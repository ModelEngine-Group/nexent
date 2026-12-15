# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Public assistant message statistics and the Runtime projection unit names."""

from typing import Literal

from pydantic import BaseModel, NonNegativeInt

PENDING_TURN_METRICS = "turn_metrics_pending"
TURN_METRICS = "turn_metrics"
Coverage = Literal["complete", "partial", "unknown"]


class UsageCoverage(BaseModel):
    total: Coverage = "unknown"
    input: Coverage = "unknown"
    output: Coverage = "unknown"
    cache: Coverage = "unknown"


class TurnModelUsage(BaseModel):
    total_tokens: NonNegativeInt | None = None
    input_tokens: NonNegativeInt | None = None
    output_tokens: NonNegativeInt | None = None
    cached_input_tokens: NonNegativeInt | None = None
    uncached_input_tokens: NonNegativeInt | None = None
    coverage: UsageCoverage


class TurnContextUsage(BaseModel):
    used_tokens: NonNegativeInt | None = None
    window_tokens: NonNegativeInt | None = None
    count_source: Literal["estimated"] | None = None
    auto_compaction_enabled: bool | None = None
    compaction_trigger_tokens: NonNegativeInt | None = None


class AppliedCompaction(BaseModel):
    before_tokens: NonNegativeInt
    after_tokens: NonNegativeInt


class TurnCompaction(BaseModel):
    applied_count: NonNegativeInt | None = None
    latest: AppliedCompaction | None = None


class TurnMetricsResponse(BaseModel):
    schema_version: Literal[1]
    run_id: str
    server_e2e_ms: NonNegativeInt | None = None
    usage: TurnModelUsage
    context: TurnContextUsage
    compaction: TurnCompaction
