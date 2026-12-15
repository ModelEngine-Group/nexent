# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import pytest
from jinja2 import Environment, meta
from nexent.core.prompts import load_prompt
from runtime.agentos.prepared_skill_creator import (
    get_nl2skill_prompt_template,
)




class TestNl2SkillPromptTemplate:
    """Skill creation keeps its language and rendering behavior."""

    def test_skill_template_missing_resource_raises(self, mocker):
        mocker.patch(
            "nexent.core.agents.prompt.meta.load_prompt",
            side_effect=FileNotFoundError("File not found"),
        )
        with pytest.raises(FileNotFoundError):
            get_nl2skill_prompt_template("zh")


class TestNl2SkillPromptTemplateJinja:
    """Test cases for Jinja2 template rendering in get_nl2skill_prompt_template."""

    def test_jinja_rendering_without_existing_skill(self, mocker):
        """Test Jinja2 rendering with no existing_skill (should skip conditional blocks)"""
        mock_yaml_load = mocker.patch('yaml.safe_load')

        mock_yaml_load.return_value = {
            "system_prompt": "Hello {% if existing_skill %}{{ existing_skill.name }}{% else %}World{% endif %}",
            "user_prompt": "Request: test"
        }

        result = get_nl2skill_prompt_template(language='zh', existing_skill=None)

        assert result["system_prompt"] == "Hello World"
        assert result["user_prompt"] == "Request: test"

    def test_jinja_rendering_with_tags_array(self, mocker):
        """Test Jinja2 rendering with existing_skill tags as array"""
        mock_yaml_load = mocker.patch('yaml.safe_load')

        mock_yaml_load.return_value = {
            "system_prompt": "Tags: {{ existing_skill.tags | join(', ') }}",
            "user_prompt": ""
        }

        existing_skill = {
            "name": "skill-with-tags",
            "description": "A skill with multiple tags",
            "tags": ["python", "backend", "api"],
            "content": "Content here"
        }

        result = get_nl2skill_prompt_template(language='zh', existing_skill=existing_skill)

        assert "python" in result["system_prompt"]
        assert "backend" in result["system_prompt"]
        assert "api" in result["system_prompt"]
