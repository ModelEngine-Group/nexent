# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Unit policy boundaries; external protocol evidence lives in the formal Case."""
from copy import deepcopy
import json
import math
from pathlib import Path

import pytest

from nexent.core.ext_components.aidp.retrieval_config import (
    ALL_CHANNELS, CHANNELS, SEARCH_METHODS, active_channels, build_payload, merge_config, normalize_method, normalize_rerank_method, prepare_config, resolve_config, validate_config,
)


@pytest.mark.parametrize("fixture", json.loads((Path(__file__).parents[1] / "fixtures/aidp_retrieval_config.json").read_text()))
def test_shared_frontend_python_policy_fixtures(fixture):
    resolved = resolve_config(fixture["config"])
    for key, value in fixture["expected"].items():
        assert resolved[key] == value, (fixture["name"], key)


@pytest.mark.parametrize("method", sorted(SEARCH_METHODS))
def test_complete_payload_filters_channels(method):
    payload = build_payload(validate_config({"search_method": method, "top_k": 7, "hybrid_top_k": 2, "graph_top_k": 2, "multi_modal": False}), "query", ["kb"])
    assert payload["topk"] == 7
    assert payload["multi_modal_enable"] is False
    assert not {"top_k", "multi_modal", "candidate_topk", "metadata_condition", "file_reorder_enable"} & payload.keys()
    channels = active_channels(method)
    if channels & set(CHANNELS[:2]):
        hybrid = payload["hybrid_search_config"]
        assert hybrid["hybrid_top_k"] == 2
        for channel, prefix in zip(CHANNELS, ("vector", "full_text")):
            assert (f"{prefix}_candidates" in hybrid) == (channel in channels)
            if channel in channels:
                assert hybrid[f"{prefix}_candidates"] == 10
                assert hybrid[f"{prefix}_score_threshold"] == 0
    else:
        assert "hybrid_search_config" not in payload
    assert ("graph_search_config" in payload) == ("graph_search" in channels)
    if "graph_search" in channels:
        assert payload["graph_search_config"] == {"graph_top_k": 2, "graph_score_threshold": 0, "graph_reranking_enable": True}

    # Default caps are omitted from the payload; AIDP fills in its own values.
    default_payload = build_payload(validate_config({"search_method": method, "multi_modal": False}), "query", ["kb"])
    if channels & set(CHANNELS[:2]):
        assert "hybrid_top_k" not in default_payload["hybrid_search_config"]
    if "graph_search" in channels:
        assert "graph_top_k" not in default_payload["graph_search_config"]
        assert "graph_score_threshold" in default_payload["graph_search_config"]
        assert "graph_reranking_enable" in default_payload["graph_search_config"]


def test_fixed_candidates_ignore_null_layers_and_do_not_mutate_input():
    base = {"top_k": 10, "vector_candidates": 30, "reranking_enable": False, "multi_modal": False}
    original = deepcopy(base)
    merged = merge_config(base, {"top_k": 10, "vector_candidates": None, "multi_modal": None})
    resolved = resolve_config(merged)
    assert resolved["vector_candidates"] == 30
    assert "vector_candidates" not in {k for k, v in merged.items() if v is None}
    assert resolved["full_text_candidates"] == 10
    assert resolved["graph_reranking_enable"] is False
    payload = build_payload(validate_config(merged), "q", ["kb"])
    assert "reranking_mode" not in payload
    assert payload["multi_modal_enable"] is False
    assert base == original


@pytest.mark.parametrize("config,field", [
    ({"top_k":0},"top_k"), ({"top_k":True},"top_k"), ({"top_k":1.5},"top_k"),
    ({"vector_candidates":0},"vector_candidates"), ({"vector_candidates":501},"vector_candidates"),
    *[({key: value}, key) for key in ("hybrid_top_k", "graph_top_k") for value in ("0", 0.0, False, -1)],
    ({"search_method": "vector_search", "hybrid_top_k": 0, "top_k": 4}, "hybrid_top_k"),
    ({"hybrid_top_k": 0, "graph_top_k": 6}, "hybrid_top_k"),
    ({"hybrid_top_k": 0, "vector_candidates": 4}, "vector_candidates"),
    ({"hybrid_top_k":101},"hybrid_top_k"), ({"graph_top_k":101},"graph_top_k"),
    ({"full_text_candidates":"7"},"full_text_candidates"), ({"score_threshold":math.nan},"score_threshold"),
    ({"graph_score_threshold":math.inf},"graph_score_threshold"), ({"score_threshold":True},"score_threshold"),
    ({"reranking_enable":False,"graph_reranking_enable":True},"graph_reranking_enable"),
    ({"hybrid_top_k":8,"graph_top_k":5},"hybrid_top_k"),
    ({"hybrid_top_k":8,"graph_top_k":5,"graph_reranking_enable":False},"hybrid_top_k"),
    ({"search_method":"full_text_search","hybrid_top_k":6,"full_text_candidates":5},"full_text_candidates"),
    ({"search_method":"vector_search","hybrid_top_k":11},"hybrid_top_k"),
    ({"search_method":"graph_search","graph_top_k":11},"graph_top_k"),
    ({"search_method":"vector_search|"},"search_method"), ({"search_method":""},"search_method"),
    ({"search_method":"unknown"},"search_method"), ({"query_expansion_enable":1},"query_expansion_enable"),
])
def test_strict_validation(config, field):
    with pytest.raises(ValueError, match=field):
        validate_config(config)


@pytest.mark.parametrize("method", sorted(SEARCH_METHODS))
def test_zero_caps_use_defaults(method):
    legacy = {"search_method": method, "hybrid_top_k": 0, "graph_top_k": 0}
    effective = validate_config(legacy)
    assert effective["hybrid_top_k"] == effective["graph_top_k"] == 5
    assert effective == resolve_config(legacy) == validate_config({}, inherited=legacy)
    payload = build_payload(effective, "query", ["kb"])
    assert payload == build_payload(validate_config({"search_method": method}), "query", ["kb"])
    assert "hybrid_top_k" not in payload.get("hybrid_search_config", {})
    assert "graph_top_k" not in payload.get("graph_search_config", {})
    assert ("hybrid_search_config" in payload) == (method != "graph_search")
    assert ("graph_search_config" in payload) == ("graph_search" in method)


@pytest.mark.parametrize("key", ["hybrid_top_k", "graph_top_k"])
def test_sparse_caps_preserve_missing_fields(key):
    submitted = {key: 0}
    assert prepare_config(submitted, {key: 3}) == {key: 5}
    assert prepare_config({}, submitted) == {}
    assert prepare_config({"top_k": 10}, submitted) == {"top_k": 10}
    assert prepare_config({key: 3}, submitted) == {key: 3}
    assert submitted == {key: 0}


@pytest.mark.parametrize("k", [10, 100])
def test_boundary_default_caps_and_jargon(k):
    c = resolve_config({"top_k": k, "reranking_mode":"jargon_coverage", "vector_candidates":500, "full_text_candidates":1})
    assert c["top_k"] == k
    assert c["hybrid_top_k"] == c["graph_top_k"] == 5
    assert resolve_config({"hybrid_top_k":5,"graph_top_k":5})["top_k"] == 10
    # Both caps at default: AIDP fills the omitted values, so 5+5>7 is allowed.
    assert validate_config({"top_k": 7})["top_k"] == 7
    # Inactive-channel fields are skipped even when their values are valid.
    assert validate_config({"search_method": "vector_search", "graph_reranking_enable": True})["search_method"] == "vector_search"
    assert validate_config({"search_method": "vector_search", "graph_score_threshold": 0.5})["search_method"] == "vector_search"


def test_method_normalization_and_inactive_quota():
    assert normalize_method("graph_search|vector_search|graph_search") == "vector_search|graph_search"
    assert normalize_method("graph_search|vector_search|full_text_search") == ALL_CHANNELS
    p = build_payload(validate_config({"search_method":"graph_search","hybrid_top_k":0,"graph_top_k":5,"vector_candidates":0}),"q",["kb"])
    assert "hybrid_search_config" not in p
    vector = build_payload(validate_config({"search_method":"vector_search","hybrid_top_k":5,"graph_top_k":0}),"q",["kb"])
    assert "graph_search_config" not in vector


def test_fixed_candidates_are_not_followed_by_layer_equality():
    saved = {"top_k": 10, "vector_candidates": 10, "full_text_candidates": 30, "hybrid_top_k": 2, "graph_top_k": 2}
    effective = validate_config(merge_config(saved, {"top_k": 7}))
    assert effective["vector_candidates"] == 10
    assert effective["full_text_candidates"] == 30
    assert prepare_config({"vector_candidates": 30}, {"top_k": 30}) == {"vector_candidates": 30}
    assert prepare_config({"vector_candidates": 10}, {"top_k": 30}) == {"vector_candidates": 10}
    assert prepare_config({"search_method": "hybrid_search"}, {})["search_method"] == ALL_CHANNELS
    with pytest.raises(ValueError, match="fixed value required"):
        prepare_config({"vector_candidates": None}, {})


def test_payload_uses_prepared_config_without_revalidation(monkeypatch):
    from nexent.core.ext_components.aidp import retrieval_config as policy
    effective = validate_config({"top_k": 10})
    def unexpected(*args):
        raise AssertionError("Payload must not validate or resolve configuration again")
    monkeypatch.setattr(policy, "validate_config", unexpected)
    monkeypatch.setattr(policy, "resolve_config", unexpected)
    first = policy.build_payload(effective, "first", ["kb"])
    second = policy.build_payload(effective, "second", ["kb"])
    assert first["topk"] == second["topk"] == 10
    assert first["search_method"] == second["search_method"] == ALL_CHANNELS


@pytest.mark.parametrize("patch", [
    {"top_k": 1, "vector_candidates": True},
    {"top_k": 10, "vector_candidates": 10.0},
    {"top_k": 10, "full_text_candidates": 10.0},
])
def test_submission_types_are_checked_before_candidate_values_are_saved(patch):
    with pytest.raises(ValueError, match="candidates"):
        prepare_config(patch, {})


def test_partial_submission_checks_relations_against_trusted_inheritance():
    inherited = {"top_k": 10, "search_method": "vector_search", "hybrid_top_k": 6}
    with pytest.raises(ValueError, match="vector_candidates"):
        prepare_config({"vector_candidates": 5}, inherited)
    assert prepare_config({"vector_candidates": 10}, inherited) == {"vector_candidates": 10}


@pytest.mark.parametrize("method", [
    "doc_name",
    "ontology_entity_enhance",
    "ontology_rule_enhance",
    "doc_name|ontology_rule_enhance",
    "doc_name|ontology_entity_enhance|ontology_rule_enhance",
])
def test_rerank_method_payload_sends_only_the_method(method):
    payload = build_payload(
        validate_config({"rerank_method": method}),
        "q",
        ["kb"],
    )
    assert payload["fusion_rerank_param"] == {"rerank_method": method}
    assert "ontology_enhance_enable" not in payload
    assert "rule_enable" not in payload


def test_rerank_method_defaults_off_without_payload_fields():
    resolved = resolve_config({"top_k": 10})
    assert resolved["rerank_method"] == ""
    payload = build_payload(validate_config({}), "q", ["kb"])
    assert "fusion_rerank_param" not in payload


def test_rerank_method_is_independent_from_reranking_enable():
    payload = build_payload(
        validate_config({
            "reranking_enable": False,
            "rerank_method": "ontology_entity_enhance",
        }),
        "q",
        ["kb"],
    )
    assert payload["fusion_rerank_param"] == {
        "rerank_method": "ontology_entity_enhance"
    }


@pytest.mark.parametrize("method", [
    "bogus",
    "doc_name|",
    "doc_name|doc_name",
    "doc_name|bogus",
])
def test_rerank_method_rejects_invalid_combinations(method):
    with pytest.raises(ValueError, match="rerank_method"):
        validate_config({"rerank_method": method})


def test_rerank_method_empty_is_not_validated():
    assert validate_config({"rerank_method": ""})["rerank_method"] == ""
    assert validate_config({"rerank_method": None})["rerank_method"] == ""


def test_prepare_config_keeps_rerank_method_sparse():
    assert prepare_config({"rerank_method": "doc_name"}, {}) == {
        "rerank_method": "doc_name"
    }
    assert prepare_config({}, {"rerank_method": "doc_name"}) == {}


def test_normalize_rerank_method_uses_canonical_order():
    assert normalize_rerank_method(
        "ontology_rule_enhance|doc_name|ontology_entity_enhance"
    ) == "doc_name|ontology_entity_enhance|ontology_rule_enhance"
