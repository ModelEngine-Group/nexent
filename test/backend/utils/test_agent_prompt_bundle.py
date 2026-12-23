# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""D1 contracts for Management-owned Agent prompt templates."""

from pathlib import Path

import pytest

from nexent.core.agents.prompt.policies import common_behavior_guidance
from nexent.core.agents.prompt import AgentPromptComposer
from nexent.core.prompts import load_prompt

from nexent.core.agents.prompt.selection import (
    load_agent_prompt_bundle,
)
from nexent.core.agents.prompt.context_inputs import (
    build_context_inputs,
)


@pytest.mark.parametrize("language", ["zh", "en"])
@pytest.mark.parametrize("is_manager", [False, True])
def test_ut_be_dpr_001_system_sections_keep_existing_context_metadata(language, is_manager):
    """UT-BE-DPR-001: fixed YAML sections retain context item identity and order."""
    bundle = load_agent_prompt_bundle(is_manager=is_manager, language=language)
    items = build_context_inputs(
        language=language,
        is_manager=is_manager,
        prompt="configured duty",
        prompt_bundle=bundle,
    )

    ids = [item.id for item in items]
    assert ids[0] == "system:header"
    assert "system:duty" in ids
    assert "system:execution_flow" in ids
    assert "system:code_norms" in ids
    assert ids.index("system:header") < ids.index("system:duty") < ids.index("system:code_norms")
    assert next(item for item in items if item.id == "system:header").priority == 100
    assert next(item for item in items if item.id == "system:header").metadata["authority"] == "platform"
    assert next(item for item in items if item.id == "system:header").source == ("agent_prompt:header",)
    assert "configured duty" in next(item for item in items if item.id == "system:duty").content["text"]
    assert bundle.system_sections["header"]


def test_ut_be_dpr_002_unsupported_language_fails_before_template_read():
    """UT-BE-DPR-002: unsupported locales cannot silently fall back."""
    with pytest.raises(ValueError, match="language"):
        load_agent_prompt_bundle(is_manager=False, language="fr")


def test_ut_be_dpr_002_unknown_variable_in_complete_template_is_rejected():
    """UT-BE-DPR-002: variable validation runs after structural validation."""
    template = {**load_prompt("en", "agent/common_system"), **load_prompt("en", "agent/agent_worker")}
    template["system_sections"]["header"] = "{{private_unknown_variable}}"
    with pytest.raises(ValueError, match="system_sections.header") as error:
        load_agent_prompt_bundle(is_manager=False, language="en", template_override=template, portable=True)
    assert "private_unknown_variable" not in str(error.value)


def test_ut_be_dpr_002_known_variable_in_wrong_section_is_rejected():
    """UT-BE-DPR-002: a placeholder valid elsewhere cannot enter the header."""
    template = {**load_prompt("en", "agent/common_system"), **load_prompt("en", "agent/agent_worker")}
    template["system_sections"]["header"] = "{{duty}}"
    with pytest.raises(ValueError, match="system_sections.header"):
        load_agent_prompt_bundle(is_manager=False, language="en", template_override=template, portable=True)


def test_ut_be_dpr_003_manager_orchestration_only_for_available_agents():
    """UT-BE-DPR-003: manager instructions cannot expose unavailable delegates."""
    manager = load_agent_prompt_bundle(is_manager=True, language="en")
    leaf = load_agent_prompt_bundle(is_manager=False, language="en")
    manager_items = build_context_inputs(
        is_manager=True,
        language="en",
        worker_agents={"worker": {"description": "available"}},
        prompt_bundle=manager,
    )
    leaf_items = build_context_inputs(is_manager=False, language="en", prompt_bundle=leaf)
    unavailable_items = build_context_inputs(
        is_manager=False, language="en",
        worker_agents={"unavailable": {"description": "not authorized"}},
        prompt_bundle=leaf,
    )

    manager_text = str(manager_items)
    leaf_text = str(leaf_items)
    assert "manager_agent" in manager.template
    assert "user's requested format" in manager_text.lower()
    assert "worker" in manager_text
    assert "worker_agent:unavailable" not in manager_text
    assert "manager_agent" not in leaf.template
    assert "delegate" not in leaf_text.lower()
    assert "worker_agent:unavailable" not in str(unavailable_items)


def test_ut_be_cftp_002_production_prompts_use_only_the_final_tag_contract():
    """UT-BE-cftp-002: model-facing completion prompts contain no final-answer tool call."""
    template_dir = Path(__file__).parents[3] / "sdk" / "nexent" / "core" / "prompts"
    prompt_paths = [
        *template_dir.glob("*/cores/smolagents/chat.yaml"),
        *template_dir.glob("*/cores/smolagents/nl2agent.yaml"),
        *template_dir.glob("*/cores/shared/artifact.yaml"),
    ]

    assert prompt_paths
    for path in prompt_paths:
        content = path.read_text(encoding="utf-8")
        assert "<final_answer>" in content, path
        assert "<final>" not in content, path
        assert "</final>" not in content, path
        assert "final_answer(" not in content, path
    for language in ("en", "zh"):
        business = load_prompt(language, "meta/nl2agent")["system_prompt"]
        smolagents = load_prompt(language, "cores/smolagents/nl2agent")
        jiuwen = load_prompt(language, "cores/jiuwen/nl2agent")
        shared = load_prompt(language, "cores/shared/nl2agent")
        naming = load_prompt(language, "meta/name_regeneration")
        assert "<final_answer>" in smolagents["smolagents_final"]
        assert "<code>" in shared["text_examples"]
        assert all("<code>" not in content for content in jiuwen.values())
        for content in (business, *jiuwen.values(), *shared.values(), *naming.values()):
            assert "<final_answer>" not in content


def test_ut_be_dpr_004_orphan_yaml_field_is_rejected():
    """UT-BE-DPR-004: the loader keeps only fields with active consumers."""
    template = {**load_prompt("en", "agent/common_system"), **load_prompt("en", "agent/agent_worker")}
    template["verification"] = {"pre_messages": "unused"}
    with pytest.raises(ValueError, match="root fields"):
        load_agent_prompt_bundle(is_manager=False, language="en", template_override=template, portable=True)


def test_ut_be_dpr_007_backend_uses_canonical_sandbox_configuration():
    """UT-BE-DPR-007: prompt assembly consumes the const-owned sandbox level."""
    source = (
        Path(__file__).parents[3]
        / "backend/management/services/agent/preparation/compiler.py"
    ).read_text(encoding="utf-8")

    assert 'os.getenv("NEXENT_SANDBOX_DEFAULT_LEVEL"' not in source
    assert "NEXENT_SANDBOX_DEFAULT_LEVEL," in source
    assert "sandbox_workspace_enabled=not is_local_python_executor" in source
    assert "verification_enabled=verification_config.enabled" in source


@pytest.mark.parametrize("language", ["zh", "en"])
def test_ut_be_dpr_007_actual_bundle_gates_optional_sections(language):
    """UT-BE-DPR-007: actual YAML sections follow local and sandbox run facts."""
    from nexent.core.agents.context.rendering import ContextItemRenderer

    bundle = load_agent_prompt_bundle(is_manager=False, language=language)
    local = build_context_inputs(
        is_manager=False,
        language=language,
        restricted_python_authorized_imports=["json"],
        prompt_bundle=bundle,
    )
    sandbox = build_context_inputs(
        is_manager=False,
        language=language,
        enable_planning=True,
        verification_enabled=True,
        sandbox_workspace_enabled=True,
        restricted_python_authorized_imports=["json"],
        skills=[{"name": "writer", "description": "Write documents"}],
        prompt_bundle=bundle,
    )

    local_ids = {item.id for item in local}
    sandbox_ids = {item.id for item in sandbox}
    sandbox_text = "\n".join(
        message["content"][0]["text"]
        for message in ContextItemRenderer().render(sandbox)
    )
    assert "system:restricted_python_execution" in local_ids
    assert "system:sandbox_workspace_guidance" not in local_ids
    assert "system:sandbox_workspace_guidance" in sandbox_ids
    assert "system:restricted_python_execution" not in sandbox_ids
    assert "create_plan" in sandbox_text
    assert "Verification feedback" in sandbox_text
    assert "read_skill_md" in sandbox_text


def test_ut_be_dpr_009_shared_loader_is_a_thin_template_provider():
    """UT-BE-DPR-009: Both services delegate the prompt contract to the SDK."""
    loader_source = (
        Path(__file__).parents[3]
        / "sdk/nexent/core/agents/prompt/selection.py"
    ).read_text(encoding="utf-8")

    assert "_REQUIRED_SECTIONS" not in loader_source
    assert "_FIELD_VARIABLES" not in loader_source
    assert "jinja2" not in loader_source
    assert "AgentPromptBundle.from_resource" in loader_source
    from nexent.core.agents.prompt.selection import load_agent_prompt_bundle as shared_loader

    assert load_agent_prompt_bundle is shared_loader


def test_ut_be_dpr_009_context_adapter_requires_an_explicit_bundle():
    """UT-BE-DPR-009: Backend cannot reload Management templates implicitly."""
    context_source = (
        Path(__file__).parents[3] / "sdk/nexent/core/agents/prompt/context_inputs.py"
    ).read_text(encoding="utf-8")

    assert "nexent.core.agents.prompt.selection" not in context_source
    with pytest.raises(TypeError, match="prompt_bundle"):
        build_context_inputs()


def test_ut_be_dpr_012_obsolete_joint_optimizer_is_removed():
    """UT-BE-DPR-012: the unused experimental optimizer has no remaining files."""
    repository_root = Path(__file__).parents[3]
    tune_root = repository_root / "experimental" / "tune"

    assert not (tune_root / "joint_prompt_pool.yaml").exists()
    assert not (tune_root / "joint_optimizer.py").exists()
    for path in (repository_root / "experimental").rglob("*.py"):
        assert "joint_prompt_pool" not in path.read_text(encoding="utf-8")
