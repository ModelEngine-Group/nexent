# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""
Unit tests for nexent.core.tools.read_skill_config_tool module.

This test module follows the pattern from test_ragflow_search_tool.py with proper mocking.
"""
import json
import os
import sys
import types
import tempfile
import shutil
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
import yaml


# ---------------------------------------------------------------------------
# Prepare mocks for external dependencies BEFORE any SDK imports.
# ---------------------------------------------------------------------------

# -- smolagents ---------------------------------------------------------------
class _MockTool:
    """A proper class that Tool can inherit from."""
    def __init__(self, *args, **kwargs):
        pass


_mock_smolagents = MagicMock()
_mock_smolagents_tools = types.ModuleType("smolagents.tools")
_mock_smolagents_tools.Tool = _MockTool
_mock_smolagents.tools = _mock_smolagents_tools

# -- namespace package stubs --------------------------------------------------
SDK_SOURCE_ROOT = Path(__file__).resolve().parents[4] / "sdk"

_mock_sdk = types.ModuleType("sdk")
_mock_sdk.__path__ = [str(SDK_SOURCE_ROOT)]

_mock_sdk_nexent = types.ModuleType("sdk.nexent")
_mock_sdk_nexent.__path__ = [str(SDK_SOURCE_ROOT / "nexent")]

_mock_sdk_nexent_core = types.ModuleType("sdk.nexent.core")
_mock_sdk_nexent_core.__path__ = [str(SDK_SOURCE_ROOT / "nexent" / "core")]

_mock_sdk_nexent_core_tools = types.ModuleType("sdk.nexent.core.tools")
_mock_sdk_nexent_core_tools.__path__ = [str(SDK_SOURCE_ROOT / "nexent" / "core" / "tools")]

_mock_nexent = types.ModuleType("nexent")
_mock_nexent_skills = types.ModuleType("nexent.skills")


# -- Register all mocks in sys.modules ----------------------------------------
_MODULE_MOCKS = {
    "smolagents": _mock_smolagents,
    "smolagents.tools": _mock_smolagents_tools,
    "sdk": _mock_sdk,
    "sdk.nexent": _mock_sdk_nexent,
    "sdk.nexent.core": _mock_sdk_nexent_core,
    "sdk.nexent.core.tools": _mock_sdk_nexent_core_tools,
    "nexent": _mock_nexent,
    "nexent.skills": _mock_nexent_skills,
}
sys.modules.update(_MODULE_MOCKS)


# -- Mock SkillManager for nexent.skills ------------------------------------
class MockSkillManager:
    """Mock SkillManager for testing."""
    def __init__(self, local_skills_dir=None, agent_id=None, tenant_id=None, version_no=0):
        self.local_skills_dir = local_skills_dir
        self.agent_id = agent_id
        self.tenant_id = tenant_id
        self.version_no = version_no

    def resolve_skill_dir(self, skill_name, tenant_id=None):
        if self.local_skills_dir:
            return os.path.join(self.local_skills_dir, skill_name)
        return skill_name

    def load_skill(self, name, tenant_id=None):
        return {"name": name}


_mock_nexent_skills.SkillManager = MockSkillManager


# -- Now import the module under test ---------------------------------------
from sdk.nexent.core.tools.read_skill_config_tool import (
    ReadSkillConfigTool,
    _uncached_read_skill_config_tool,
    _read_skill_config_without_context,
)


# ---------------------------------------------------------------------------
# Test fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def temp_skills_dir():
    """Create a temporary directory for skills storage."""
    temp_dir = tempfile.mkdtemp()
    yield temp_dir
    shutil.rmtree(temp_dir, ignore_errors=True)


def config_file_path(skill_dir):
    """Return the standard skill config path and create its parent directory."""
    config_dir = os.path.join(skill_dir, "config")
    os.makedirs(config_dir, exist_ok=True)
    return os.path.join(config_dir, "config.yaml")


@pytest.fixture
def skill_with_config(temp_skills_dir):
    """Create a sample skill with config.yaml file."""
    skill_name = "test-config-skill"
    skill_dir = os.path.join(temp_skills_dir, skill_name)
    os.makedirs(skill_dir)

    config_content = {
        "path": {
            "temp_skill": "/mnt/nexent/skills/tmp/"
        },
        "options": {
            "max_retries": 3,
            "timeout": 60
        }
    }
    config_file = config_file_path(skill_dir)
    with open(config_file, 'w', encoding='utf-8') as f:
        yaml.dump(config_content, f)

    return skill_dir, skill_name, config_content


@pytest.fixture
def skill_with_empty_config(temp_skills_dir):
    """Create a sample skill with empty config.yaml file."""
    skill_name = "empty-config-skill"
    skill_dir = os.path.join(temp_skills_dir, skill_name)
    os.makedirs(skill_dir)

    config_file = config_file_path(skill_dir)
    with open(config_file, 'w', encoding='utf-8') as f:
        f.write("")

    return skill_dir, skill_name


@pytest.fixture
def skill_without_config(temp_skills_dir):
    """Create a sample skill without config.yaml file."""
    skill_name = "no-config-skill"
    skill_dir = os.path.join(temp_skills_dir, skill_name)
    os.makedirs(skill_dir)

    skill_md = os.path.join(skill_dir, "SKILL.md")
    with open(skill_md, 'w', encoding='utf-8') as f:
        f.write("---\nname: no-config-skill\ndescription: No config skill\n---\n# Content")

    return skill_dir, skill_name


@pytest.fixture
def skill_with_invalid_yaml(temp_skills_dir):
    """Create a sample skill with invalid config.yaml file."""
    skill_name = "invalid-config-skill"
    skill_dir = os.path.join(temp_skills_dir, skill_name)
    os.makedirs(skill_dir)

    config_file = config_file_path(skill_dir)
    with open(config_file, 'w', encoding='utf-8') as f:
        f.write("invalid: yaml: content: [not proper")

    return skill_dir, skill_name


@pytest.fixture
def skill_with_list_yaml(temp_skills_dir):
    """Create a sample skill with config.yaml that is a list instead of dict."""
    skill_name = "list-config-skill"
    skill_dir = os.path.join(temp_skills_dir, skill_name)
    os.makedirs(skill_dir)

    config_file = config_file_path(skill_dir)
    with open(config_file, 'w', encoding='utf-8') as f:
        yaml.dump(["item1", "item2"], f)

    return skill_dir, skill_name


# ---------------------------------------------------------------------------
# Test classes
# ---------------------------------------------------------------------------


class TestExecute:
    """Test execute method."""

    def test_execute_none_skill_name(self, temp_skills_dir):
        """Test execute with None skill_name."""
        tool = ReadSkillConfigTool(local_skills_dir=temp_skills_dir)
        result = tool.execute(None)
        assert "[Error]" in result
        assert "skill_name" in result.lower()

    def test_execute_empty_config(self, skill_with_empty_config, temp_skills_dir):
        """Test execute with empty config.yaml file."""
        skill_dir, skill_name = skill_with_empty_config
        tool = ReadSkillConfigTool(local_skills_dir=temp_skills_dir)
        result = tool.execute(skill_name)
        assert result == "{}"

    def test_execute_invalid_yaml(self, skill_with_invalid_yaml, temp_skills_dir):
        """Test execute with invalid YAML content."""
        skill_dir, skill_name = skill_with_invalid_yaml
        tool = ReadSkillConfigTool(local_skills_dir=temp_skills_dir)
        result = tool.execute(skill_name)
        assert "[Error]" in result
        assert "Failed to parse" in result or "yaml" in result.lower()

    def test_execute_yaml_list_instead_of_dict(self, skill_with_list_yaml, temp_skills_dir):
        """Test execute when config.yaml contains a list instead of dict."""
        skill_dir, skill_name = skill_with_list_yaml
        tool = ReadSkillConfigTool(local_skills_dir=temp_skills_dir)
        result = tool.execute(skill_name)
        assert "[Error]" in result
        assert "YAML dictionary" in result or "must contain" in result.lower()


class TestExecuteEdgeCases:
    """Test edge cases for execute method."""

    def test_execute_config_file_is_directory(self, temp_skills_dir):
        """Test execute when config.yaml is actually a directory."""
        skill_name = "config-is-dir-skill"
        skill_dir = os.path.join(temp_skills_dir, skill_name)
        os.makedirs(skill_dir)
        config_file = config_file_path(skill_dir)
        os.makedirs(config_file)

        tool = ReadSkillConfigTool(local_skills_dir=temp_skills_dir)
        result = tool.execute(skill_name)

        assert "[Error]" in result
        assert "config.yaml" in result.lower()


class TestModuleFunctions:
    """Test module-level tool functions."""

    def test_read_skill_config_without_context(self, temp_skills_dir):
        """Test _read_skill_config_without_context reads from temp dir."""
        result = _read_skill_config_without_context("test-skill")
        assert "[Error]" in result
        assert "not found" in result.lower()

    def test_forward_delegates_to_execute(self, temp_skills_dir):
        """Test forward method delegates to execute."""
        tool = ReadSkillConfigTool(local_skills_dir=temp_skills_dir)
        result = tool.forward("test-skill")
        assert result == tool.execute("test-skill")
