# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""D1 contracts for SDK-owned fixed system prompts."""

from pathlib import Path
from types import SimpleNamespace

import pytest
import tomllib

def test_ut_sdk_dpr_012_fixed_prompt_resource_is_packaged():
    """UT-SDK-DPR-012: the fixed YAML is declared as SDK package data."""
    repository_root = Path(__file__).parents[4]
    pyproject = tomllib.loads(
        (repository_root / "sdk" / "pyproject.toml").read_text(encoding="utf-8")
    )

    package_data = pyproject["tool"]["setuptools"]["package-data"]
    assert "en/*/*.yaml" in package_data["nexent.core.prompts"]
    prompt_root = repository_root / "sdk/nexent/core/prompts"
    assert (prompt_root / "zh/agent/human_interaction.yaml").is_file()
    assert (prompt_root / "en/agent/context_summary.yaml").is_file()
    assert (prompt_root / "en/agent/answer_verifier.yaml").is_file()


@pytest.mark.parametrize("language", ["zh", "en"])
def test_ut_sdk_dpr_012_fixed_hitl_prompt_matches_the_selected_transport(language):
    from nexent.core.agents.prompt.clarification import clarification_policy, native_clarification_policy
    from nexent.core.prompts import load_prompt

    policy = load_prompt(language, "agent/human_interaction")["clarification_policy"]
    assert "<code>" not in policy and "print" not in policy
    assert ("不要重复这些问题" if language == "zh" else "Do not repeat the questions") in policy
    assert "single_choice" in policy and "allow_other" in policy

    for render in (clarification_policy, native_clarification_policy):
        result = render("fixture_form", language)
        assert policy.replace("ask_user", "fixture_form") in result
        assert "ask_user" not in result
        assert ("<code>" in result) is (render is clarification_policy)
        assert ("fixture_form(questions=" in result) is (render is clarification_policy)


def test_ut_sdk_dpr_012_summary_defaults_and_explicit_overrides():
    """UT-SDK-DPR-012: SDK resources supply defaults without blocking overrides."""
    from nexent.core.agents.context.config import ContextManagerConfig
    from nexent.core.prompts import load_prompt

    config = ContextManagerConfig()
    assert config.summary_system_prompt == load_prompt("en", "agent/context_summary")["system_prompt"]
    assert config.incremental_summary_system_prompt == load_prompt(
        "en", "agent/context_summary",
    )["incremental_system_prompt"]

    overridden = ContextManagerConfig(
        summary_system_prompt="custom summary",
        incremental_summary_system_prompt="custom incremental summary",
    )
    assert overridden.summary_system_prompt == "custom summary"
    assert overridden.incremental_summary_system_prompt == "custom incremental summary"


def test_ut_sdk_dpr_012_verifier_uses_sdk_fixed_prompt():
    """UT-SDK-DPR-012: final verification reads its system prompt from SDK resources."""
    from nexent.core.agents.cores.smolagents.verification import VerificationController
    from nexent.core.prompts import load_prompt

    controller = VerificationController.__new__(VerificationController)
    controller.config = SimpleNamespace(pass_score=0.75, strictness="balanced")
    messages = controller._build_verifier_messages(
        "task",
        "candidate",
        "evidence",
        policy={
            "task_profile": "evidence",
            "evidence_required": True,
            "tool_error_check_required": True,
        },
    )
    assert messages[0].content[0]["text"] == load_prompt("en", "agent/answer_verifier")["system_prompt"]


@pytest.mark.parametrize(
    "args",
    [
        ("fr", "agent/human_interaction", ValueError),
        ("en", "agent/missing", FileNotFoundError),
        ("en", "../agent/context_summary", ValueError),
    ],
)
def test_ut_sdk_dpr_012_fixed_prompt_lookup_rejects_unknown_paths(args):
    """UT-SDK-DPR-012: invalid fixed-prompt paths fail without fallback text."""
    from nexent.core.prompts import load_prompt

    language, path, error = args
    with pytest.raises(error):
        load_prompt(language, path)
