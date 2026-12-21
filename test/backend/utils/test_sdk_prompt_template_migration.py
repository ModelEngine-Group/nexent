# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Backend compatibility checks for SDK-owned prompt templates."""

import json
from pathlib import Path

import pytest
import yaml
from nexent.core.prompts import load_prompt


ROOT = Path(__file__).parents[3]
# Baseline captures the committed SDK resources at merge 32fa76ef6.
BASELINE = json.loads(
    (ROOT / "test" / "assets" / "sdk_prompt_migration_hashes.json").read_text(
        encoding="utf-8"
    )
)

def test_ut_be_fps_001_backend_prompt_files_are_migrated():
    """UT-BE-FPS-001: prompt YAML has one packaged owner."""
    assert not list((ROOT / "backend" / "prompts").rglob("*.yaml"))


def test_ut_be_fps_002_memory_services_load_sdk_prompt_resources():
    """UT-BE-FPS-002: direct memory consumers retain their original messages."""
    from management.services.memory.extraction import FaMemoryExtractor
    from management.services.memory.dreaming.summarizer import _load_prompt

    extractor = FaMemoryExtractor(
        tenant_id="tenant", user_id="user", agent_id="1", conversation_id="conv",
    )
    assert extractor._load_prompt() == load_prompt("en", "memory/fa_extraction")
    messages = extractor._build_messages("final answer", "question")
    assert messages[0]["content"] == extractor._load_prompt()["system"]
    assert "final answer" in messages[1]["content"]
    assert _load_prompt() == load_prompt("en", "memory/dreaming_user")


def test_ut_be_fps_002_memory_resource_failure_is_not_silenced(mocker):
    """UT-BE-FPS-002: missing SDK resources fail before model invocation."""
    from management.services.memory.extraction import FaMemoryExtractor
    from management.services.memory.dreaming.summarizer import _load_prompt

    extractor = FaMemoryExtractor(
        tenant_id="tenant", user_id="user", agent_id="1", conversation_id="conv",
    )
    mocker.patch(
        "nexent.core.agents.prompt.memory.load_prompt",
        side_effect=FileNotFoundError("missing"),
    )
    with pytest.raises(FileNotFoundError):
        extractor._build_messages("final answer")
    with pytest.raises(FileNotFoundError):
        _load_prompt()


def test_ut_be_fps_003_sdk_package_data_covers_yaml_resources():
    """UT-BE-FPS-003: moved assets are included in the SDK wheel layout."""
    import tomllib

    config = tomllib.loads((ROOT / "sdk" / "pyproject.toml").read_text(encoding="utf-8"))
    patterns = config["tool"]["setuptools"]["package-data"]["nexent.core.prompts"]
    assert "zh/*/*.yaml" in patterns
    assert "en/*/*.yaml" in patterns
    assert "zh/cores/*/*.yaml" in patterns
    assert "en/cores/*/*.yaml" in patterns


@pytest.mark.parametrize("language", ["en", "zh"])
def test_memory_prompts_render_substitutions_and_output_structure(language):
    from nexent.core.agents.prompt.memory import compose_memory_prompt

    extraction = load_prompt(language, "memory/fa_extraction")
    messages = compose_memory_prompt("memory_extraction", {
        "user_query": "line one\nline two", "final_answer": "answer",
        "turn_time": "2026-03-14T20:00:00+08:00",
    }, template_override=extraction)
    assert "<memory-item>" in messages.user and "</memory-item>" in messages.user
    assert "line one\nline two" in messages.user and "answer" in messages.user
    assert "2026-03-14T20:00:00+08:00" in messages.user
    assert "2026-03-15" in messages.user and "10:00" in messages.user
    unanchored = compose_memory_prompt("memory_extraction", {
        "user_query": "tomorrow", "final_answer": "answer",
    }, template_override=extraction)
    assert extraction["unknown_time_policy"] in unanchored.user
    assert "2026-03-15" not in unanchored.user
    tool_policy = load_prompt(language, "agent/memory_tool_policy")["policy"]
    assert "YYYY-MM-DD" in tool_policy and "store_memory" in tool_policy

    dreaming = compose_memory_prompt("memory_dreaming", {
        "task_mode": "single", "max_chars": 4321, "attempt": 1,
        "validation_feedback": "none", "source": "Source evidence",
    }, template_override=load_prompt(language, "memory/dreaming_user"))
    assert "<summary>\n## " in dreaming.user and "</summary>" in dreaming.user
    assert "4321" in dreaming.user and "Source evidence" in dreaming.user

    assert "2025-03-01" not in dreaming.system
    assert "2026-12-02" not in dreaming.system
