# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import json
from unittest.mock import MagicMock, patch

import pytest

from contracts.errors.exceptions import AppException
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


# ---------------------------------------------------------------------------
# Analysis LLM reply parsing and report-structure validation
# ---------------------------------------------------------------------------


def _valid_report_payload():
    return {
        "summary": "整体表现良好",
        "top_issues": [
            {"severity": "high", "problem": "知识库检索偏低", "detail": "d", "fix": "f"}
        ],
        "suggestions": [{"action": "优化检索 prompt"}],
    }


def test_call_analysis_llm_and_parse_recovers_fenced_json():
    payload = _valid_report_payload()
    fenced = "```json\n" + json.dumps(payload, ensure_ascii=False) + "\n```"
    with patch.object(analysis, "invoke_chat_prompt_in_worker", MagicMock(return_value=fenced)):
        assert analysis._call_analysis_llm_and_parse(
            {"judge_model_id": 1}, MagicMock(), "t1", user_id="u1"
        ) == payload


def test_call_analysis_llm_and_parse_recovers_prose_wrapped_json():
    payload = _valid_report_payload()
    prose = "分析如下：" + json.dumps(payload, ensure_ascii=False) + "，请查收。"
    with patch.object(analysis, "invoke_chat_prompt_in_worker", MagicMock(return_value=prose)):
        assert analysis._call_analysis_llm_and_parse(
            {"judge_model_id": 1}, MagicMock(), "t1", user_id="u1"
        ) == payload


def test_call_analysis_llm_and_parse_no_json_raises():
    with patch.object(analysis, "invoke_chat_prompt_in_worker", MagicMock(return_value="no json here")):
        with pytest.raises(AppException):
            analysis._call_analysis_llm_and_parse(
                {"judge_model_id": 1}, MagicMock(), "t1", user_id="u1"
            )


def test_validate_analysis_report_payload_accepts_contract_shape():
    data = _valid_report_payload()
    assert analysis._validate_analysis_report_payload(data) is data


@pytest.mark.parametrize(
    "bad, expected_fragment",
    [
        ("not-a-dict", "must be a JSON object"),
        ({"top_issues": [], "suggestions": []}, "'summary'"),
        ({"summary": 123, "top_issues": [], "suggestions": []}, "'summary'"),
        ({"summary": "  ", "top_issues": [], "suggestions": []}, "'summary'"),
        ({"summary": "s", "top_issues": "none", "suggestions": []}, "'top_issues' must be a list"),
        ({"summary": "s", "top_issues": [None], "suggestions": []}, "'top_issues'"),
        ({"summary": "s", "top_issues": [{"problem": " "}], "suggestions": []}, "'problem'"),
        # Required keys must be real strings, not str()-coercible objects.
        ({"summary": "s", "top_issues": [{"problem": {"text": "x"}}], "suggestions": []}, "'problem'"),
        ({"summary": "s", "top_issues": [], "suggestions": [{"action": ["x"]}]}, "'action'"),
        # Optional content fields crash the detail page when non-string:
        # React renders them as text children.
        ({"summary": "s", "top_issues": [{"problem": "p", "detail": {"text": "x"}}], "suggestions": []}, "'detail'"),
        ({"summary": "s", "top_issues": [{"problem": "p", "fix": ["step"]}], "suggestions": []}, "'fix'"),
        ({"summary": "s", "top_issues": [{"problem": "p", "severity": 3}], "suggestions": []}, "'severity'"),
        ({"summary": "s", "top_issues": [], "suggestions": "none"}, "'suggestions' must be a list"),
        ({"summary": "s", "top_issues": [], "suggestions": [{"note": "x"}]}, "'action'"),
    ],
)
def test_validate_analysis_report_payload_rejects_malformed(bad, expected_fragment):
    with pytest.raises(AppException, match=expected_fragment):
        analysis._validate_analysis_report_payload(bad)


def test_validate_analysis_report_payload_accepts_optional_null_fields():
    """Optional fields may be missing or null — only wrong TYPES are rejected."""
    data = {
        "summary": "s",
        "top_issues": [{"problem": "p", "detail": None, "fix": None, "severity": None}],
        "suggestions": [{"action": "a"}],
    }
    assert analysis._validate_analysis_report_payload(data) is data


def test_generate_analysis_report_impl_rejects_malformed_before_persist():
    """A report that fails structure validation must raise and never reach
    the persistence call."""
    run = {
        "agent_evaluation_id": 5,
        "status": "COMPLETED",
        "analysis_report": None,
        "evaluator_config": {},
        "judge_model_id": 1,
    }
    persist = MagicMock()
    malformed = json.dumps({"summary": "s", "top_issues": "bad"})
    with patch.object(analysis, "get_agent_evaluation", MagicMock(return_value=run)), \
         patch.object(analysis, "list_agent_evaluation_cases", MagicMock(return_value=[])), \
         patch.object(analysis, "invoke_chat_prompt_in_worker", MagicMock(return_value=malformed)), \
         patch.object(analysis, "update_agent_evaluation_analysis_report", persist):
        with pytest.raises(AppException, match="'top_issues' must be a list"):
            analysis.generate_analysis_report_impl(5, "t1", user_id="u1")
    persist.assert_not_called()
