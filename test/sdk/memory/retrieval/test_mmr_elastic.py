# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Regression tests for elastic MMR candidate pooling."""

import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../../../..", "sdk"))

from nexent.memory.models import (
    MemoryLayer,
    PipelineMemoryRecord,
    RetrievalSource,
)
from nexent.memory.retrieval.mmr import MMRDeduplicator, _jaccard_similarity


def _make_record(record_id, content, fused_score=0.5):
    return PipelineMemoryRecord(
        record_id=record_id,
        content=content,
        score=fused_score,
        source=RetrievalSource.AGENT_SHORT_TERM,
        is_external=False,
        tenant_id="t1",
        layer=MemoryLayer.AGENT,
        fused_score=fused_score,
    )


def test_le_200_candidates_all_enter_mmr():
    candidates = [
        _make_record(str(i), f"content {i}", 0.9 - i * 0.001) for i in range(100)
    ]
    mmr = MMRDeduplicator(
        mmr_final_k=5, mmr_candidate_top_k=200, mmr_candidate_max=200
    )
    result = mmr.dedupe(candidates)
    assert len(result) <= 5
    assert len(result) > 0


def test_gt_200_candidates_truncated_by_fused_score():
    candidates = [
        _make_record(str(i), f"unique content number {i}", 0.5 + i * 0.001)
        for i in range(300)
    ]
    mmr = MMRDeduplicator(
        mmr_final_k=5, mmr_candidate_top_k=300, mmr_candidate_max=200
    )
    result = mmr.dedupe(candidates)
    assert len(result) <= 5
    top_ids = {r.record_id for r in result}
    high_score_ids = {str(i) for i in range(200, 300)}
    assert len(top_ids & high_score_ids) > 0


def test_boundary_at_exactly_200():
    candidates = [
        _make_record(str(i), f"content {i}", 0.9 - i * 0.001) for i in range(200)
    ]
    mmr = MMRDeduplicator(
        mmr_final_k=5, mmr_candidate_top_k=200, mmr_candidate_max=200
    )
    result = mmr.dedupe(candidates)
    assert len(result) <= 5
    assert len(result) > 0


def test_configured_candidate_top_k_bounds_pool_size():
    candidates = [
        _make_record(str(i), f"unique content number {i}", 0.9 - i * 0.001)
        for i in range(30)
    ]
    mmr = MMRDeduplicator(
        mmr_final_k=20, mmr_candidate_top_k=10, mmr_candidate_max=200
    )
    result = mmr.dedupe(candidates)
    assert len(result) == 10


def test_empty_candidates():
    mmr = MMRDeduplicator()
    assert mmr.dedupe([]) == []


def test_single_candidate():
    mmr = MMRDeduplicator(mmr_final_k=5)
    result = mmr.dedupe([_make_record("1", "only one", 0.9)])
    assert len(result) == 1


def test_jaccard_similarity_identical():
    assert _jaccard_similarity("hello world", "hello world") == 1.0


def test_jaccard_similarity_completely_different():
    assert _jaccard_similarity("hello world", "foo bar") == 0.0


def test_jaccard_similarity_partial_overlap():
    sim = _jaccard_similarity("hello world foo", "hello world bar")
    assert 0.0 < sim < 1.0


def test_jaccard_similarity_empty_strings():
    assert _jaccard_similarity("", "hello") == 0.0
    assert _jaccard_similarity("hello", "") == 0.0


def test_mmr_lambda_validation():
    with pytest.raises(ValueError):
        MMRDeduplicator(mmr_lambda=-0.1)
    with pytest.raises(ValueError):
        MMRDeduplicator(mmr_lambda=1.5)


def test_mmr_final_k_validation():
    with pytest.raises(ValueError):
        MMRDeduplicator(mmr_final_k=0)


def test_mmr_duplicate_threshold_validation():
    with pytest.raises(ValueError):
        MMRDeduplicator(mmr_duplicate_threshold=-0.1)


def test_near_duplicates_pruned():
    r1 = _make_record("1", "the quick brown fox jumps over the lazy dog", 0.95)
    r2 = _make_record("2", "the quick brown fox jumps over the lazy dog", 0.90)
    r3 = _make_record("3", "completely different content here today", 0.85)
    mmr = MMRDeduplicator(mmr_final_k=5, mmr_duplicate_threshold=0.9)
    result = mmr.dedupe([r1, r2, r3])
    ids = {r.record_id for r in result}
    assert "1" in ids
    assert "3" in ids


def test_diverse_results_selected():
    candidates = [
        _make_record("1", "python programming language", 0.9),
        _make_record("2", "java programming language", 0.85),
        _make_record("3", "cooking recipes for dinner", 0.8),
        _make_record("4", "machine learning algorithms", 0.75),
    ]
    mmr = MMRDeduplicator(
        mmr_final_k=3, mmr_lambda=0.5, mmr_duplicate_threshold=0.9
    )
    result = mmr.dedupe(candidates)
    assert len(result) == 3
