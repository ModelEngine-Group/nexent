# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Acceptance tests for the closed CodeAgent output protocol."""

import pytest
from nexent.core.agents.cores.smolagents.output_protocol import ExecutableAction, ExplicitFinalAnswer, ModelOutputProtocolError, NonterminalThought, ProtocolErrorReason, classify_model_output, extract_max_step_summary, has_meaningful_visible_content


@pytest.mark.parametrize("output", [None, {"text": "Not a model text response"}])
def test_max_step_summary_rejects_non_text_output(output):
    assert extract_max_step_summary(output) == ""


@pytest.mark.parametrize(
    ("output", "reason"),
    [
        ("\u200b\u2060\ufeff", ProtocolErrorReason.EMPTY_VISIBLE_CONTENT),
        ("<code>print(1)", ProtocolErrorReason.MALFORMED_ACTION),
        ("<code></code>", ProtocolErrorReason.MALFORMED_ACTION),
        (
            "<code>if True:</code><code>print(1)</code>",
            ProtocolErrorReason.MALFORMED_ACTION,
        ),
        (
            "<final_answer>done</final_answer><code>print('late')</code>",
            ProtocolErrorReason.INVALID_FINAL_ENVELOPE,
        ),
        (
            "<display:python>print(1)</display>",
            ProtocolErrorReason.UNSUPPORTED_OR_TAG_ONLY_OUTPUT,
        ),
        (
            "<tool_call>{}</tool_call>",
            ProtocolErrorReason.UNSUPPORTED_OR_TAG_ONLY_OUTPUT,
        ),
        ("<|python_tag|>{}", ProtocolErrorReason.MALFORMED_ACTION),
        (
            "<|channel|>analysis<code>print(1)</code>",
            ProtocolErrorReason.MALFORMED_ACTION,
        ),
    ],
)
def test_ac_001_ac_002_invalid_code_outputs_are_protocol_errors(output, reason):
    with pytest.raises(ModelOutputProtocolError) as exc_info:
        classify_model_output(output, protocol="code_action")

    assert exc_info.value.reason == reason


@pytest.mark.parametrize("output", ["plain final answer", "```python\nprint(1)\n```", "思考：还需要查询"])
def test_oc_022_bare_text_is_nonterminal(output):
    assert isinstance(classify_model_output(output, protocol="code_action"), NonterminalThought)


def test_ac_008_length_finish_reason_is_never_executable_or_final():
    with pytest.raises(ModelOutputProtocolError) as exc_info:
        classify_model_output(
            "<final_answer>partial</final_answer>",
            protocol="code_action",
            finish_reason="length",
        )

    assert exc_info.value.reason == ProtocolErrorReason.TRUNCATED_GENERATION


@pytest.mark.parametrize("prefix", [
    "思考：需要确认用户缺失的信息。\n\n代码：\n",
    "Think: Use the available tool.\n\nCode:\n",
    "Thought: Check the result.\nCode: ",
    "代码：\n",
    "Code:\n",
])
@pytest.mark.parametrize("legacy", [False, True])
def test_platform_think_code_preamble_is_not_an_invalid_action(prefix, legacy):
    code = "some_tool('done')"
    envelope = f"```<run>\n{code}\n```" if legacy else f"<code>{code}</code>"

    assert classify_model_output(prefix + envelope, protocol="code_action") == ExecutableAction(
        code=code, legacy_format=legacy,
    )


@pytest.mark.parametrize("output", [
    "Think: Need more data.\nCode:\n<code>ask_user(</code>",
    "<code>print(1)</code><final_answer>done</final_answer>suffix",
])
def test_preamble_does_not_relax_action_boundaries(output):
    with pytest.raises(ModelOutputProtocolError):
        classify_model_output(output, protocol="code_action")



@pytest.mark.parametrize(
    "code",
    [
        'text = "</code>"\nprint(text)',
        'value = "<think>data</think><code>example</code>"\n# </think> comment\nprint(value)',
        'text = "<code>nested</code>"\nprint(text)',
        "text = '''<code>\ninside\n</code>'''\nprint(text)",
        'text = f"literal </code> {1 + 1}"\nprint(text)',
        "# </code> is documentation\nprint(1)",
    ],
)
def test_ac_021_protocol_markers_inside_python_literals_and_comments_are_preserved(
    code,
):
    result = classify_model_output(f"<code>{code}</code>", protocol="code_action")

    assert result == ExecutableAction(code=code)


def test_ac_004_final_envelope_preserves_arbitrary_payload():
    payload = (
        "\n<skill># Skill\n```python\nprint('<xml/>')\n```\n🙂</skill>\n"
        "<display:python>print(1)</display>\n"
    )
    result = classify_model_output(
        f"<final_answer>{payload}</final_answer>",
        protocol="code_action",
    )

    assert result == ExplicitFinalAnswer(answer=payload)


@pytest.mark.parametrize(
    "output",
    [
        "<final_answer></final_answer>",
        "<final_answer>one</final_answer><final_answer>two</final_answer>",
        "<final_answer><final_answer>nested</final_answer></final_answer>",
        "<final_answer>unfinished",
    ],
)
def test_cftp_001_invalid_final_envelopes_in_code_action_mode_are_rejected(output):
    with pytest.raises(ModelOutputProtocolError) as exc_info:
        classify_model_output(output, protocol="code_action")

    assert exc_info.value.reason == ProtocolErrorReason.INVALID_FINAL_ENVELOPE


@pytest.mark.parametrize("prefix", [
    "outside", "</think>", "<think>unfinished", "<think>one</think>narration",
    "<think>one</think><think>two</think>", "<think>one<think>two</think></think>",
])

def test_ordinary_final_envelope_accepts_descriptive_prefix(prefix):
    output = prefix + "<final_answer>inside</final_answer>"
    assert classify_model_output(output, protocol="code_action") == (
        ExplicitFinalAnswer(answer="inside")
    )
    with pytest.raises(ModelOutputProtocolError) as exc:
        classify_model_output(output, protocol="final_envelope")
    assert exc.value.reason == ProtocolErrorReason.INVALID_FINAL_ENVELOPE
