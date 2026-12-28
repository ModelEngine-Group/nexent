# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Unit policy boundaries; external protocol evidence lives in the formal Case."""
from copy import deepcopy
import json
import math
from pathlib import Path

import pytest

from nexent.core.ext_components.aidp.metadata_filter import build_metadata_condition, normalize_metadata_filter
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
        assert payload["graph_search_config"] == {"graph_top_k": 2, "graph_score_threshold": 0, "graph_reranking_enable": True, "with_logic_chain": False}

    # Default caps are omitted from the payload; AIDP fills in its own values.
    default_payload = build_payload(validate_config({"search_method": method, "multi_modal": False}), "query", ["kb"])
    legacy = validate_config({"search_method": method, "multi_modal": False, "hybrid_top_k": 0, "graph_top_k": 0})
    assert legacy["hybrid_top_k"] == legacy["graph_top_k"] == 5
    assert build_payload(legacy, "query", ["kb"]) == default_payload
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


@pytest.mark.parametrize("method", sorted(SEARCH_METHODS))
@pytest.mark.parametrize("enabled", [True, False])
def test_trace_switch_is_independent_of_reranking(method, enabled):
    inherited = {"search_method": method, "with_logic_chain": not enabled}
    patch = prepare_config({"with_logic_chain": enabled, "reranking_enable": False}, inherited)
    assert patch["with_logic_chain"] is enabled
    payload = build_payload(validate_config(patch, inherited), "query", ["kb"])
    assert "with_logic_chain" not in payload
    if "graph_search" in active_channels(method):
        assert payload["graph_search_config"]["with_logic_chain"] is enabled
    else:
        assert "graph_search_config" not in payload


@pytest.mark.parametrize(("text", "expected"), [
    ("+9007199254740993", 9007199254740993), ("-9007199254740993", -9007199254740993),
    ("1.", 1.0), ("+.5", 0.5), ("-1.25e2", -125.0),
])
def test_numeric_filter_preserves_value(text, expected):
    condition = {"field_name": "count", "field_type": "number", "operator": ">=", "value": text}
    request = build_metadata_condition(normalize_metadata_filter({"enabled": True, "conditions": [condition]}))
    assert request["conditions"][0]["value"] == expected


@pytest.mark.parametrize("text", [
    "9007199254740993.", "1.234567890123456789", "1e-400", "1e309", "1e-9999999999999999999",
])
def test_numeric_filter_rejects_lossy_conversion(text):
    condition = {"field_name": "count", "field_type": "number", "operator": ">=", "value": text}
    with pytest.raises(ValueError):
        normalize_metadata_filter({"enabled": True, "conditions": [condition]})


def test_disabled_filter_omits_inactive_numeric_conditions():
    condition = {"field_name": "count", "field_type": "number", "operator": "=", "value": "9007199254740993."}
    config = normalize_metadata_filter({"enabled": False, "conditions": [condition]})
    assert build_metadata_condition(config) is None


def test_numeric_filter_keeps_all_conditions_at_the_limit():
    conditions = [
        {"field_name": "count", "field_type": "number", "operator": "=", "value": f"+{i}"}
        for i in range(21)
    ]
    config = {"enabled": True, "match": "any", "conditions": conditions[:20]}
    payload = build_metadata_condition(normalize_metadata_filter(config))
    assert payload["logical_operator"] == "or"
    assert [item["value"] for item in payload["conditions"]] == list(range(20))
    with pytest.raises(ValueError, match="1-20 conditions"):
        normalize_metadata_filter({**config, "conditions": conditions})


@pytest.mark.parametrize(("operator", "date", "expected"), [
    ("before", "2026-12-19 10:30:10", 1797647410),
    ("after", "2026-12-19 10:30:30", 1797647430),
    ("after", "2026-12-18", 1797523200),
])
def test_date_filter_uses_utc8_unix_seconds(operator, date, expected):
    field = "中" * 21 + "a"
    condition = {"field_name": field, "field_type": "date", "operator": operator, "value": date}
    config = {"enabled": True, "match": "any", "conditions": [condition]}
    payload = build_metadata_condition(normalize_metadata_filter(config))
    assert payload == {
        "logical_operator": "or",
        "conditions": [{"name": field, "comparison_operator": operator, "value": expected}],
    }
    assert isinstance(payload["conditions"][0]["value"], int)
    for invalid in (
        {"field_name": field + "a"}, {"value": "2026-02-30 10:30:10"},
        {"value": date + ".999"}, {"value": date + "+08:00"}, {"value": date + "-05:00"},
    ):
        with pytest.raises(ValueError):
            normalize_metadata_filter({**config, "conditions": [{**condition, **invalid}]})
