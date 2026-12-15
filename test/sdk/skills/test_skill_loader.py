# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""
Unit tests for nexent.skills.skill_loader module.
"""
import sys
import os
import importlib.util
import types
from unittest.mock import MagicMock

import pytest

# Resolve relative SDK helper imports without initializing the full SDK.
skills_package = types.ModuleType("nexent.skills")
skills_package.__path__ = [os.path.join(os.path.dirname(__file__), "../../../sdk/nexent/skills")]
sys.modules["nexent.skills"] = skills_package

# Load skill_loader module directly without nexent package imports
spec = importlib.util.spec_from_file_location(
    "nexent.skills.skill_loader",
    os.path.join(os.path.dirname(__file__), "../../../sdk/nexent/skills/skill_loader.py")
)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
SkillLoader = module.SkillLoader


class TestSkillLoaderParse:
    """Test SkillLoader.parse method."""

    def test_parse_ignores_unknown_fields(self):
        """Test that unknown fields are ignored during parsing."""
        content = """---
name: minimax-docx
author: MiniMaxAI
version: 1.0
license: MIT
output_type: file
output_mime_types:
  - application/pdf
description: Process DOCX files
---
# Content
"""
        result = SkillLoader.parse(content)
        assert result["name"] == "minimax-docx"
        assert result["description"] == "Process DOCX files"
        # author, version, license should be ignored

    def test_parse_missing_frontmatter_raises(self):
        """Test that missing frontmatter raises ValueError."""
        content = "# Just content\nNo frontmatter"
        with pytest.raises(ValueError, match="YAML frontmatter"):
            SkillLoader.parse(content)

    def test_parse_missing_description_raises(self):
        """Test that missing description field raises ValueError."""
        content = """---
name: no-desc
---
# Content
"""
        with pytest.raises(ValueError, match="'description' field"):
            SkillLoader.parse(content)

class TestSkillLoaderFixYamlFrontmatter:
    """Test SkillLoader._fix_yaml_frontmatter method."""

    def test_preserve_block_scalar_pipe(self):
        """Test that block scalar with pipe (|) is preserved."""
        frontmatter = """name: test
content: |
  Line 1
  Line 2
"""
        fixed = SkillLoader._fix_yaml_frontmatter(frontmatter)
        assert "content: |" in fixed

    def test_preserve_block_scalar_gt(self):
        """Test that block scalar with greater-than (>) is preserved."""
        frontmatter = """name: test
content: >
  Line 1
"""
        fixed = SkillLoader._fix_yaml_frontmatter(frontmatter)
        assert "content: >" in fixed


class TestSkillLoaderToSkillMd:
    """Test SkillLoader.to_skill_md method."""

    def test_to_skill_md_with_allowed_tools(self):
        """Test converting skill dict with allowed-tools."""
        skill_dict = {
            "name": "tool-skill",
            "description": "A tool skill",
            "allowed-tools": ["tool1", "tool2"],
            "content": "# Body"
        }
        result = SkillLoader.to_skill_md(skill_dict)
        assert "allowed-tools:" in result
        assert "- tool1" in result
        assert "- tool2" in result

    def test_to_skill_md_with_file_output_metadata(self):
        """Test preserving the artifact contract when serializing a skill."""
        skill_dict = {
            "name": "file-skill",
            "description": "A file-producing skill",
            "script_outputs": {
                "scripts/render_pdf.py": {
                    "kind": "file",
                    "mime_types": ["application/pdf"],
                }
            },
            "content": "# Body",
        }

        result = SkillLoader.to_skill_md(skill_dict)

        assert "output_type:" not in result
        assert "output_mime_types:" not in result
        assert "script_outputs:" in result
        assert "scripts/render_pdf.py:" in result

    def test_to_skill_md_with_tags(self):
        """Test converting skill dict with tags."""
        skill_dict = {
            "name": "tagged-skill",
            "description": "A tagged skill",
            "tags": ["python", "ml"],
            "content": "# Body"
        }
        result = SkillLoader.to_skill_md(skill_dict)
        assert "tags:" in result
        assert "- python" in result
        assert "- ml" in result


class TestSkillLoaderLoad:
    """Test SkillLoader.load method."""

    def test_load_file_not_found(self):
        """Test that loading non-existent file raises FileNotFoundError."""
        with pytest.raises(FileNotFoundError):
            SkillLoader.load("/nonexistent/path/SKILL.md")

    def test_load_success(self, tmp_path):
        """Test successful loading of a skill file from disk."""
        skill_content = """---
name: loaded-skill
description: A skill loaded from file
allowed-tools:
  - tool1
tags:
  - test
---
# Loaded Content
This skill was loaded from a file.
"""
        skill_file = tmp_path / "SKILL.md"
        skill_file.write_text(skill_content, encoding="utf-8")

        result = SkillLoader.load(str(skill_file))

        assert result["name"] == "loaded-skill"
        assert result["description"] == "A skill loaded from file"
        assert result["allowed_tools"] == ["tool1"]
        assert result["tags"] == ["test"]
        assert "Loaded Content" in result["content"]
        assert result["source_path"] == str(skill_file)


class TestSkillLoaderEdgeCases:
    """Test edge cases for SkillLoader."""

    def test_parse_with_invalid_yaml_falls_back_to_regex(self):
        """Test parsing with invalid YAML falls back to regex extraction."""
        content = """---
name: test
description: Test
    indented: value
---
# Body
"""
        # YAML parsing fails, but regex extraction succeeds since name/description are valid
        result = SkillLoader.parse(content)
        assert result["name"] == "test"
        assert result["description"] == "Test"

    def test_parse_with_yaml_list_frontmatter_raises(self):
        """Test that YAML frontmatter which parses to a list raises ValueError."""
        content = """---
[item1, item2]
---
# Body
"""
        # Frontmatter is a YAML list (not a dict), so regex fallback extracts nothing
        # and raises because 'name' field is missing
        with pytest.raises(ValueError, match="'name' field"):
            SkillLoader.parse(content)

    def test_regex_extract_block_scalar_with_empty_lines(self):
        """Test regex extraction with empty lines in block scalar content."""
        frontmatter = """name: test
description: >
  Line 1

  Line 2
"""
        result = SkillLoader._extract_frontmatter_by_regex(frontmatter)
        assert "description" in result
        assert "Line 1" in result["description"]
        assert "Line 2" in result["description"]

    def test_regex_extract_block_scalar_stops_at_unindented(self):
        """Test regex extraction stops at unindented line."""
        frontmatter = """name: test
description: >
  Line 1
unindented_line
  Line 2
"""
        result = SkillLoader._extract_frontmatter_by_regex(frontmatter)
        assert "description" in result
        assert "Line 1" in result["description"]
        assert "unindented_line" not in result["description"]

    def test_regex_extract_tags_inline(self):
        """Test regex extraction of tags from inline list format."""
        frontmatter = """name: test
description: Test skill
tags: [python, ml, data]
"""
        result = SkillLoader._extract_frontmatter_by_regex(frontmatter)
        assert result["tags"] == ["python", "ml", "data"]

    def test_regex_extract_allowed_tools_inline(self):
        """Test regex extraction of allowed-tools from inline list format."""
        frontmatter = """name: test
description: Test skill
allowed-tools: [tool1, tool2, tool3]
"""
        result = SkillLoader._extract_frontmatter_by_regex(frontmatter)
        assert result["allowed-tools"] == ["tool1", "tool2", "tool3"]

class TestSkillLoaderFileEncoding:
    """Test file decoding paths that are not exercised by text-only parsing."""

    def test_load_utf8_bom_file(self, tmp_path):
        skill_file = tmp_path / "SKILL.md"
        skill_file.write_bytes(
            "---\nname: bom-skill\ndescription: bom description\n---\nBody".encode("utf-8-sig")
        )

        assert SkillLoader.load(str(skill_file))["name"] == "bom-skill"

    def test_load_utf16_file_without_bom(self, tmp_path):
        skill_file = tmp_path / "SKILL.md"
        skill_file.write_bytes(
            "---\nname: utf16-skill\ndescription: utf16 description\n---\nBody".encode("utf-16-le")
        )

        assert SkillLoader.load(str(skill_file))["description"] == "utf16 description"

    @pytest.mark.parametrize("encoding", ["utf-16", "utf-32"])
    def test_load_unicode_bom_files(self, tmp_path, encoding):
        skill_file = tmp_path / "SKILL.md"
        skill_file.write_bytes(
            "---\nname: unicode-skill\ndescription: decoded\n---\nBody".encode(encoding)
        )

        assert SkillLoader.load(str(skill_file))["name"] == "unicode-skill"

    def test_load_gb18030_file(self, tmp_path):
        skill_file = tmp_path / "SKILL.md"
        skill_file.write_bytes(
            "---\nname: chinese-skill\ndescription: 中文说明\n---\n正文".encode("gb18030")
        )

        assert SkillLoader.load(str(skill_file))["description"] == "中文说明"

    def test_read_rejects_bytes_when_detector_has_no_match(self, tmp_path, mocker):
        skill_file = tmp_path / "SKILL.md"
        skill_file.write_bytes(b"\x80")
        detection = MagicMock()
        detection.best.return_value = None
        mocker.patch.object(sys.modules["nexent.skills.text_codec"], "from_bytes", return_value=detection)

        with pytest.raises(UnicodeDecodeError, match="Unable to detect"):
            SkillLoader.load(str(skill_file))


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
