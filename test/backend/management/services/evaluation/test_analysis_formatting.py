# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

from management.services.evaluation import analysis


def test_normalize_cases_response():
    assert analysis._normalize_cases_response({"items": [1, 2]}) == [1, 2]
    assert analysis._normalize_cases_response([1]) == [1]
    assert analysis._normalize_cases_response(None) == []


def test_parse_case_reason():
    assert analysis._parse_case_reason("") == {}
    assert analysis._parse_case_reason('{"a": 1}') == {"a": 1}
    assert analysis._parse_case_reason("[1, 2]") == {"reason": "[1, 2]"}
    assert analysis._parse_case_reason("not-json") == {"reason": "not-json"}


def test_extract_nested_str():
    c = {"predict": {"answer": "ans"}, "inputs": {"query": "q"}}
    assert analysis._extract_nested_str(c, "predict", "answer") == "ans"
    assert analysis._extract_nested_str(c, "inputs", "query") == "q"
    assert analysis._extract_nested_str(c, "missing", "x") == ""
    assert analysis._extract_nested_str({"predict": "str"}, "predict", "answer") == ""


def test_build_analysis_failure_example_single():
    c = {
        "agent_evaluation_case_id": 1,
        "inputs": {"query": "q1"},
        "predict": {"answer": "a1"},
        "score": {"judge-a": 0.4},
        "reason": '{"judge-a": "too short"}',
    }
    ex = analysis._build_analysis_failure_example(c)
    assert ex["score"] == 0.4  # single evaluator compacted to scalar
    assert ex["reason"] == "judge-a: too short"
    assert ex["answer"] == "a1"
    assert ex["query"] == "q1"
    assert ex["case_id"] == 1


def test_build_analysis_failure_example_multi_and_clamp():
    c = {
        "agent_evaluation_case_id": 2,
        "inputs": {"query": "q" * 5000},
        "predict": {"answer": "a" * 5000},
        "score": {"judge-a": 0.2, "judge-b": 0.9},
        "reason": "raw",
    }
    ex = analysis._build_analysis_failure_example(c)
    assert ex["score"] == {"judge-a": 0.2, "judge-b": 0.9}
    assert len(ex["answer"]) == 4000
    assert len(ex["query"]) == 5000  # query is NOT clamped
    assert ex["reason"] == "reason: raw"


def test_build_analysis_failure_example_empty_reason():
    c = {
        "agent_evaluation_case_id": 3,
        "inputs": {"query": "q"},
        "predict": {"answer": "a"},
        "score": {"judge-a": 0.2, "judge-b": 0.9},
        "reason": "",
    }
    ex = analysis._build_analysis_failure_example(c)
    assert ex["reason"] == ""


def test_render_analysis_stats_block():
    block = analysis._render_analysis_stats_block(10, 7, {})
    assert "Total cases: 10" in block
    assert "Passed: 7" in block
    block2 = analysis._render_analysis_stats_block(10, 7, {"judge-a": 0.8})
    assert "judge-a" in block2


def test_render_analysis_failures_block():
    assert analysis._render_analysis_failures_block([]) == "\nNo failed cases."
    exs = [
        {
            "query": "q\nwith\nnewlines",
            "score": {"judge-a": 0.1},
            "reason": "r1",
            "answer": "a1",
        },
        {"query": "q2", "score": 0.2, "reason": "", "answer": ""},
    ]
    block = analysis._render_analysis_failures_block(exs)
    assert "Case 1: Q=q with newlines" in block
    assert block.count("Reason:") == 1
    assert block.count("Answer:") == 1
    assert "Case 2" in block


def test_render_analysis_failures_block_clamps():
    exs = [
        {"query": f"q{i}", "score": 0.1, "reason": "", "answer": ""}
        for i in range(analysis.MAX_FAILURE_EXAMPLES + 2)
    ]
    block = analysis._render_analysis_failures_block(exs)
    assert block.count("Case ") == analysis.MAX_FAILURE_EXAMPLES
