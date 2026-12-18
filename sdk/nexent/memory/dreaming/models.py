# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Models shared by the three Dreaming phases."""

from __future__ import annotations

from datetime import datetime
from typing import List, Optional

from pydantic import BaseModel, Field


class DreamingCandidate(BaseModel):
    memory_id: int
    tenant_id: str
    user_id: str
    agent_id: str
    conversation_id: Optional[str] = None
    content: str
    source_turn_time: Optional[str] = None
    source_created_at: Optional[datetime] = None
    source_updated_at: Optional[datetime] = None
    recall_count: int = 0
    daily_count: int = 0
    grounded_count: int = 0
    total_retrieval_score: float = 0.0
    query_hashes: List[str] = Field(default_factory=list)
    recall_days: List[str] = Field(default_factory=list)
    concept_tags: List[str] = Field(default_factory=list)
    light_hits: int = 0
    rem_hits: int = 0
    last_recalled_at: Optional[datetime] = None
    last_light_at: Optional[datetime] = None
    last_rem_at: Optional[datetime] = None
    noise: bool = False


class DreamingMetrics(BaseModel):
    signal_count: int
    context_diversity: int
    frequency: float
    relevance: float
    query_diversity: float
    recency: float
    consolidation: float
    conceptual_richness: float
    phase_boost: float


class DreamingThresholds(BaseModel):
    min_score: float = 0.72
    min_recall_count: int = 3
    min_unique_queries: int = 2


class DreamingDecision(BaseModel):
    candidate: DreamingCandidate
    metrics: DreamingMetrics
    score: float
    promote: bool
    reason: str
    archive_suggested: bool = False
