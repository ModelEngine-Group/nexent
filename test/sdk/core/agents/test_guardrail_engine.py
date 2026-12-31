# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Unit tests for the guardrail engine, severity resolver, and refusal rendering.

Complements ``test_guardrail_checkpoints.py`` (which drives the real ``_guardrail_wrap_one``
integration). This file covers the deterministic building blocks directly so the guardrail
diff stays above the coverage target:

- ``SeverityResolver``: the hardcoded ``(severity, source) -> effective_action`` table.
- ``GuardrailEngine``: ``__init__`` (invalid-pattern skip), ``check_input`` (①),
  ``check_output`` (②), ``check_tool_args`` (③), and the internal helpers.
- Circuit breaker: a repeated identical block upgrades to ``terminate``.
- Refusal rendering: zh/en locale pick + placeholder fill.
- Message helpers: ``_msg_role`` / ``_msg_text`` / ``_set_msg_text`` / ``_find_new_input_index``.
"""

import pytest

from nexent.core.agents.contracts.config import GuardrailConfig, GuardrailRule
from nexent.core.agents.cores.smolagents.verification import GuardrailDecision, GuardrailEngine, SeverityResolver, VerificationResult, _guardrail_locale, latest_user_message_text, render_guardrail_refusal, render_tool_input_refusal

KEYWORD = "机密信息"
PATTERN = KEYWORD


def _engine(rules, default_action="pass"):
    cfg = GuardrailConfig(enabled=True, rules=rules, default_action=default_action)
    return GuardrailEngine(cfg)


def _rule(severity="block", name="confidential", pattern=PATTERN):
    return GuardrailRule(name=name, pattern=pattern, severity=severity)


def _msg(role, content):
    return {"role": role, "content": content}


def _decision(action="terminate", matched="机密信息", rule_name="confidential", source="new_input",
              user_severity="block", downgraded=True):
    vr = VerificationResult(passed=True, severity="info", event="guardrail_input")
    return GuardrailDecision(
        source=source,
        user_severity=user_severity,
        effective_action=action,
        downgraded=downgraded,
        rule_name=rule_name,
        matched_texts=[matched] if matched else [],
        verification_result=vr,
    )


# ---------------------------------------------------------------------------
# SeverityResolver
# ---------------------------------------------------------------------------

class TestSeverityResolver:
    """The hardcoded ``(user_severity, source) -> effective_action`` policy."""

    @pytest.mark.parametrize("source", ["new_input", "history", "tool_input", "tool_output"])
    def test_unknown_severity_fails_open(self, source):
        assert SeverityResolver.resolve("bogus", source) == "pass"

# ---------------------------------------------------------------------------
# GuardrailEngine.__init__
# ---------------------------------------------------------------------------

class TestEngineInit:
    def test_invalid_pattern_skipped_not_fatal(self):
        bad = GuardrailRule(name="broken", pattern="(", severity="block")  # unbalanced group
        engine = _engine([_rule(), bad])
        assert engine.rule_count == 1  # bad rule skipped, good rule kept

# ---------------------------------------------------------------------------
# check_input (checkpoint ①)
# ---------------------------------------------------------------------------

class TestCheckInput:
    def test_history_block_downgrades_to_mask_and_redacts(self):
        engine = _engine([_rule(severity="block")])
        # last user (new_input) has no keyword; the earlier user turn is history
        messages = [_msg("user", f"记住{KEYWORD}的资料"), _msg("assistant", "ok"), _msg("user", "你好")]
        decision = engine.check_input(input_messages=messages)
        assert decision.effective_action == "mask"  # history + block -> mask
        assert decision.downgraded is True
        assert decision.masked_messages is not None
        assert KEYWORD not in decision.masked_messages[0]["content"]
        assert "***" in decision.masked_messages[0]["content"]

    def test_new_input_block_wins_over_history_mask_for_overall(self):
        engine = _engine([_rule(severity="block")])
        messages = [_msg("user", f"历史{KEYWORD}"), _msg("assistant", "ok"), _msg("user", f"分析{KEYWORD}")]
        decision = engine.check_input(input_messages=messages)
        # history -> mask, new_input -> terminate; overall highest rank is terminate
        assert decision.effective_action == "terminate"

    def test_no_match_returns_pass(self):
        engine = _engine([_rule(severity="block")])
        messages = [_msg("user", "今天天气不错")]
        decision = engine.check_input(input_messages=messages)
        assert decision.effective_action == "pass"
        assert decision.passed is True
        assert decision.rule_name == ""

# ---------------------------------------------------------------------------
# check_output (checkpoint ②)
# ---------------------------------------------------------------------------

class TestCheckOutput:
    def test_mask_redacts_observation(self):
        engine = _engine([_rule(severity="mask")])
        decision = engine.check_output(
            observation=f"返回{KEYWORD}的数据", code_action="kb()")
        assert decision.effective_action == "mask"
        assert KEYWORD not in decision.cleaned_content

    def test_no_match_returns_pass(self):
        engine = _engine([_rule(severity="block")])
        decision = engine.check_output(
            observation="普通内容", code_action="kb()")
        assert decision.effective_action == "pass"

    def test_empty_observation_passes(self):
        engine = _engine([_rule(severity="block")])
        decision = engine.check_output(
            observation="", code_action="kb()")
        assert decision.effective_action == "pass"


# ---------------------------------------------------------------------------
# check_tool_args (checkpoint ③)
# ---------------------------------------------------------------------------

class TestCheckToolArgs:
    def test_mask_redacts_string_args_and_kwargs(self):
        engine = _engine([_rule(severity="mask")])
        decision = engine.check_tool_args(args=(f"正文{KEYWORD}", 42),
            kwargs={"subject": f"{KEYWORD}标题"})
        assert decision.effective_action == "mask"
        assert KEYWORD not in decision.masked_args[0]
        assert decision.masked_args[1] == 42  # non-string arg passes through
        assert KEYWORD not in decision.masked_kwargs["subject"]

    def test_no_match_returns_pass(self):
        engine = _engine([_rule(severity="block")])
        decision = engine.check_tool_args(args=("普通内容",), kwargs={})
        assert decision.effective_action == "pass"

    def test_unstringifiable_arg_does_not_break_screening(self):
        engine = _engine([_rule(severity="block")])

        class _Explodes:
            def __str__(self):
                raise ValueError("nope")

        decision = engine.check_tool_args(args=(_Explodes(), f"{KEYWORD}"), kwargs={})
        # the keyword arg still triggers a block; the exploding arg did not abort screening
        assert decision.effective_action == "block"


# ---------------------------------------------------------------------------
# Circuit breaker
# ---------------------------------------------------------------------------

class TestCircuitBreaker:
    def test_repeated_identical_block_upgrades_to_terminate(self):
        engine = _engine([_rule(severity="block")])
        engine._apply_breaker("r", KEYWORD, "tool_input", "block")
        assert engine._apply_breaker("r", KEYWORD, "tool_input", "block") == "terminate"

# ---------------------------------------------------------------------------
# Refusal rendering (zh/en locale + placeholder fill)
# ---------------------------------------------------------------------------

class TestRefusalRendering:
    def test_english_input_uses_en_template(self):
        messages = [_msg("user", "analyze the report")]
        text = render_guardrail_refusal(_decision(matched="secret"), messages)
        assert "restricted content" in text
        assert "secret" in text
        assert "confidential" in text

    def test_empty_matched_falls_back_to_latest_user_message(self):
        messages = [_msg("assistant", "hi"), _msg("user", f"提到{KEYWORD}了")]
        text = render_guardrail_refusal(_decision(matched=""), messages)
        assert KEYWORD in text  # pulled from the latest user message

    def test_tool_input_refusal_en_for_english_match(self):
        text = render_tool_input_refusal(_decision(matched="secret", source="tool_input"),
                                         tool_name="send_email")
        assert "send_email" in text
        assert "secret" in text


# ---------------------------------------------------------------------------
# Message helpers
# ---------------------------------------------------------------------------

class TestMessageHelpers:
    def test_msg_role_missing_returns_empty(self):
        assert GuardrailEngine._msg_role({"content": "x"}) == ""

    def test_msg_text_string_none_list(self):
        assert GuardrailEngine._msg_text({"content": "hi"}) == "hi"
        assert GuardrailEngine._msg_text({"content": None}) == ""
        assert GuardrailEngine._msg_text({"content": [{"text": "a"}, {"content": "b"}, "c"]}) == "abc"

    def test_set_msg_text_writes_dict_and_object(self):
        d = {"role": "user", "content": "原"}
        GuardrailEngine._set_msg_text(d, "新")
        assert d["content"] == "新"

        class _M:
            content = "原"
        m = _M()
        GuardrailEngine._set_msg_text(m, "新")
        assert m.content == "新"

# ---------------------------------------------------------------------------
# Internal scan / mask / rank helpers
# ---------------------------------------------------------------------------

class TestScanMaskRank:
    def test_mask_value_redacts_strings_passthrough_nonstrings(self):
        engine = _engine([_rule("mask")])
        matches = engine._scan(KEYWORD)
        assert KEYWORD not in engine._mask_value(f"x{KEYWORD}y", matches)
        assert engine._mask_value(123, matches) == 123  # non-string passthrough
        assert engine._mask_value(None, matches) is None

# ---------------------------------------------------------------------------
# _build_vr (VerificationResult construction per effective action)
# ---------------------------------------------------------------------------

class TestBuildVr:
    @pytest.mark.parametrize("action,severity,phase", [
        ("terminate", "blocking", "blocked"),
        ("block", "blocking", "blocked"),
        ("mask", "warning", "warning"),
        ("pass", "info", "pass"),
    ])
    def test_severity_and_phase_per_action(self, action, severity, phase):
        engine = _engine([_rule()])
        vr = engine._build_vr(_rule(), KEYWORD, action, "guardrail_input", "new_input",
                               downgraded=False)
        assert vr.severity == severity
        assert vr.phase == phase

# ---------------------------------------------------------------------------
# _pass_decision
# ---------------------------------------------------------------------------

class TestPassDecision:
    def test_pass_decision_is_pass(self):
        engine = _engine([_rule()])
        decision = engine._pass_decision("new_input", "guardrail_input")
        assert decision.effective_action == "pass"
        assert decision.passed is True
        assert decision.verification_result.passed is True
        assert decision.verification_result.event == "guardrail_input"


# ---------------------------------------------------------------------------
# Fail-open: an internal engine error degrades to pass, never blocks the agent
# ---------------------------------------------------------------------------

def _raising_scan(_self, _text):
    raise RuntimeError("simulated engine bug")


class TestFailOpen:
    def test_check_input_fail_open_on_engine_error(self, monkeypatch):
        engine = _engine([_rule()])
        monkeypatch.setattr(engine, "_scan", _raising_scan)
        decision = engine.check_input(input_messages=[_msg("user", KEYWORD)])
        assert decision.effective_action == "pass"

    def test_check_output_fail_open_on_engine_error(self, monkeypatch):
        engine = _engine([_rule()])
        monkeypatch.setattr(engine, "_scan", _raising_scan)
        decision = engine.check_output(
            observation=KEYWORD, code_action="kb()")
        assert decision.effective_action == "pass"

    def test_check_tool_args_fail_open_on_engine_error(self, monkeypatch):
        engine = _engine([_rule()])
        monkeypatch.setattr(engine, "_scan", _raising_scan)
        decision = engine.check_tool_args(args=(KEYWORD,), kwargs={})
        assert decision.effective_action == "pass"


# ---------------------------------------------------------------------------
# Module-level helpers: _guardrail_locale, latest_user_message_text
# ---------------------------------------------------------------------------

class TestModuleHelpers:
    def test_latest_user_message_text_none_when_no_user(self):
        assert latest_user_message_text([_msg("assistant", "x")]) == ""
        assert latest_user_message_text(None) == ""


# ---------------------------------------------------------------------------
# GuardrailDecision surface
# ---------------------------------------------------------------------------

class TestGuardrailDecision:
    def test_message_property_prefers_user_visible_note(self):
        dec = _decision()
        dec.verification_result.user_visible_note = "可见提示"
        dec.verification_result.repair_instruction = "修复说明"
        assert dec.message == "可见提示"
