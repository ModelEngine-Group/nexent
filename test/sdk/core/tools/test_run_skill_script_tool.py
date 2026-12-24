# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""
Unit tests for nexent.core.tools.run_skill_script_tool module.

This test module follows the pattern from test_ragflow_search_tool.py with proper mocking.
"""
import json
import logging
import os
import sys
import types
import tempfile
import shutil
from pathlib import Path
from unittest.mock import MagicMock

import pytest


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
_mock_nexent.__path__ = [str(SDK_SOURCE_ROOT / "nexent")]
_mock_nexent_skills = types.ModuleType("nexent.skills")
_mock_nexent_skills_skill_manager = types.ModuleType("nexent.skills.skill_manager")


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
    "nexent.skills.skill_manager": _mock_nexent_skills_skill_manager,
}
sys.modules.update(_MODULE_MOCKS)


# -- Mock SkillManager for nexent.skills.skill_manager -------------------------
class MockSkillNotFoundError(Exception):
    """Mock exception for skill not found."""
    def __init__(self, message=""):
        self.message = message
        super().__init__(self.message)


class MockSkillScriptNotFoundError(Exception):
    """Mock exception for script not found."""
    def __init__(self, message=""):
        self.message = message
        super().__init__(self.message)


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

    def resolve_tenant_dir(self, tenant_id=None):
        return self.local_skills_dir or ""

    def load_skill(self, name, tenant_id=None):
        return {"name": name}

    def save_skill(self, skill_data, tenant_id=None):
        """Mock save_skill that does nothing."""
        return skill_data

    def run_skill_script(self, skill_name, script_path, params, agent_id=None, tenant_id=None, version_no=0):
        """Mock run_skill_script that returns success by default."""
        return "Script executed successfully"


_mock_nexent_skills_skill_manager.SkillManager = MockSkillManager
_mock_nexent_skills_skill_manager.SkillNotFoundError = MockSkillNotFoundError
_mock_nexent_skills_skill_manager.SkillScriptNotFoundError = MockSkillScriptNotFoundError

# Also set on nexent.skills for import compatibility
_mock_nexent_skills.SkillManager = MockSkillManager


# -- Now import the module under test ---------------------------------------
from sdk.nexent.core.tools.run_skill_script_tool import (
    RunSkillScriptTool,
    SkillScriptExecutionError,
    _uncached_run_skill_script_tool,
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


@pytest.fixture
def skill_with_script(temp_skills_dir):
    """Create a sample skill with a Python script."""
    skill_name = "script-skill"
    skill_dir = os.path.join(temp_skills_dir, skill_name)
    scripts_dir = os.path.join(skill_dir, "scripts")
    os.makedirs(scripts_dir)

    # Create SKILL.md
    skill_content = """---
name: script-skill
description: A skill with scripts
---
# Content
"""
    with open(os.path.join(skill_dir, "SKILL.md"), 'w', encoding='utf-8') as f:
        f.write(skill_content)

    # Create a Python script
    script_content = '''"""Simple test script."""
import sys

def main():
    print("Hello from script")
    return 0

if __name__ == "__main__":
    sys.exit(main())
'''
    script_path = os.path.join(scripts_dir, "analyze.py")
    with open(script_path, 'w', encoding='utf-8') as f:
        f.write(script_content)

    return skill_dir, skill_name, "scripts/analyze.py"


# ---------------------------------------------------------------------------
# Test classes
# ---------------------------------------------------------------------------



class TestExecute:
    """Test execute method."""

    def test_execute_passes_run_workspace(self, temp_skills_dir):
        tool = RunSkillScriptTool(
            local_skills_dir=temp_skills_dir,
            tenant_id="test-tenant",
            workspace_path="/mnt/nexent/workdir/user/run",
        )
        mock_manager = MagicMock()
        mock_manager.run_skill_script.return_value = "Result"
        mock_manager.load_skill.return_value = {}
        tool.skill_manager = mock_manager

        tool.execute("test-skill", "script.py")

        mock_manager.run_skill_script.assert_called_once_with(
            "test-skill",
            "script.py",
            None,
            tenant_id="test-tenant",
            working_directory="/mnt/nexent/workdir/user/run",
        )

    def test_execute_workspace_source_passes_source_to_backend(self, temp_skills_dir):
        backend = MagicMock(return_value="workspace output")
        tool = RunSkillScriptTool(
            local_skills_dir=temp_skills_dir,
            agent_id=7,
            tenant_id="test-tenant",
            workspace_path="/mnt/nexent/workdir/user/run",
            execution_backend=backend,
            authorized_skill_names=["docx"],
        )
        manager = MagicMock()
        tool.skill_manager = manager

        assert tool.execute("docx", "outputs/build.js", source="workspace") == "workspace output"
        backend.assert_called_once_with(
            manager=manager,
            skill_name="docx",
            script_path="outputs/build.js",
            params=None,
            tenant_id="test-tenant",
            working_directory="/mnt/nexent/workdir/user/run",
            source="workspace",
        )

    def test_script_checks_pinned_files_before_execution(self, temp_skills_dir):
        prepare = MagicMock(side_effect=PermissionError("Skill binding changed"))
        backend = MagicMock()
        tool = RunSkillScriptTool(
            local_skills_dir=temp_skills_dir, tenant_id="test-tenant", authorized_skill_names=["docx"],
            prepare_skill=prepare, execution_backend=backend,
        )

        prepare.assert_not_called()
        assert "Skill binding changed" in tool.execute("docx", "script.py")
        prepare.assert_called_once_with("docx")
        backend.assert_not_called()

    def test_execute_workspace_failure_stops_followup_actions(self, temp_skills_dir):
        backend = MagicMock(return_value=json.dumps({"error": "SyntaxError: bad.js:12", "output": "Starting render\n"}))
        on_complete = MagicMock()
        tool = RunSkillScriptTool(
            local_skills_dir=temp_skills_dir,
            workspace_path="/mnt/nexent/workdir/user/run",
            execution_backend=backend,
            on_complete=on_complete,
            authorized_skill_names=["pptx"],
        )
        tool.skill_manager = MagicMock()

        with pytest.raises(SkillScriptExecutionError, match="Repair the script") as error:
            tool.execute("pptx", "outputs/create.js", source="workspace")

        assert str(error.value).endswith("SyntaxError: bad.js:12\n\nstdout:\nStarting render\n")
        on_complete.assert_not_called()

    def test_execute_rejects_skill_not_enabled_for_agent(self, temp_skills_dir):
        backend = MagicMock()
        tool = RunSkillScriptTool(
            local_skills_dir=temp_skills_dir,
            agent_id=7,
            execution_backend=backend,
            authorized_skill_names=["docx"],
        )

        result = tool.execute("pptx", "scripts/build.py")

        assert "PermissionError" in result
        assert "not enabled for agent 7" in result
        backend.assert_not_called()

    def test_execute_rejects_invalid_source(self, temp_skills_dir):
        backend = MagicMock()
        tool = RunSkillScriptTool(local_skills_dir=temp_skills_dir, execution_backend=backend)

        result = tool.execute("docx", "scripts/build.py", source="host")

        assert "ValueError" in result
        assert "source must be either" in result
        backend.assert_not_called()

    def test_skill_description_uses_configured_sandbox(self):
        import yaml

        assert "configured sandbox" in RunSkillScriptTool.description
        prompts = Path(__file__).resolve().parents[4] / "sdk/nexent/core/prompts"
        for lang, expected in (("en", "configured sandbox"), ("zh", "在已配置的沙箱中执行")):
            text = (prompts / lang / "agent/context_sections.yaml").read_text(encoding="utf-8")
            description = yaml.safe_load(text)["builtin_tools"]["run_skill_script"]
            assert expected in description
            assert "docker" not in description.lower()

    def test_workspace_source_requires_bound_sandbox_backend(self, temp_skills_dir):
        tool = RunSkillScriptTool(local_skills_dir=temp_skills_dir)

        result = tool.execute("docx", "outputs/build.js", source="workspace")

        assert "require an available sandbox" in result

    def test_bind_execution_backend_replaces_completion_callback(self, temp_skills_dir):
        backend = MagicMock(return_value="ok")
        old_callback = MagicMock()
        sandbox_callback = MagicMock()
        tool = RunSkillScriptTool(
            local_skills_dir=temp_skills_dir,
            on_complete=old_callback,
        )
        tool.skill_manager = MagicMock(load_skill=MagicMock(return_value={}))

        tool.bind_execution_backend(backend, on_complete=sandbox_callback)
        tool.execute("test-skill", "scripts/test.py")

        old_callback.assert_not_called()
        sandbox_callback.assert_called_once_with("ok")

    def test_execute_handles_skill_not_found(self, temp_skills_dir):
        """Test execute handles SkillNotFoundError."""
        tool = RunSkillScriptTool(local_skills_dir=temp_skills_dir)
        mock_manager = MagicMock()
        mock_manager.run_skill_script.side_effect = MockSkillNotFoundError("Skill 'test-skill' not found.")
        tool.skill_manager = mock_manager

        result = tool.execute("test-skill", "script.py")

        assert "[SkillNotFoundError]" in result
        assert "test-skill" in result

    def test_execute_handles_script_not_found(self, temp_skills_dir):
        """Test execute handles SkillScriptNotFoundError."""
        tool = RunSkillScriptTool(local_skills_dir=temp_skills_dir)
        mock_manager = MagicMock()
        mock_manager.run_skill_script.side_effect = MockSkillScriptNotFoundError("Script 'script.py' not found.")
        tool.skill_manager = mock_manager

        result = tool.execute("test-skill", "script.py")

        assert "[SkillScriptNotFoundError]" in result
        assert "script.py" in result

    def test_execute_handles_file_not_found(self, temp_skills_dir):
        """Test execute handles FileNotFoundError."""
        tool = RunSkillScriptTool(local_skills_dir=temp_skills_dir)
        mock_manager = MagicMock()
        mock_manager.run_skill_script.side_effect = FileNotFoundError("File not found")
        tool.skill_manager = mock_manager

        result = tool.execute("test-skill", "script.py")

        assert "[FileNotFoundError]" in result
        assert "File not found" in result

    def test_execute_handles_timeout(self, temp_skills_dir):
        """Test execute handles TimeoutError."""
        tool = RunSkillScriptTool(local_skills_dir=temp_skills_dir)
        mock_manager = MagicMock()
        mock_manager.run_skill_script.side_effect = TimeoutError("Script timed out")
        tool.skill_manager = mock_manager

        result = tool.execute("test-skill", "script.py")

        assert "[TimeoutError]" in result
        assert "timed out" in result.lower()

    def test_execute_publishes_structured_file_artifact(self, tmp_path):
        """Test that declared file results publish an observer event."""
        output_path = tmp_path / "report.docx"
        output_path.write_bytes(b"docx")
        observer = MagicMock()
        tool = RunSkillScriptTool(observer=observer)
        manager = MagicMock()
        manager.run_skill_script.return_value = json.dumps({
            "status": "success",
            "artifacts": [{
                "kind": "file",
                "absolute_path": str(output_path),
                "file_name": "report.docx",
                "mime_type": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                "file_size_bytes": 4,
            }],
        })
        manager.load_skill.return_value = {
            "script_outputs": {
                "scripts/generate_docx.py": {
                    "kind": "file",
                    "mime_types": [
                        "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
                    ],
                }
            },
        }
        tool.skill_manager = manager

        tool.execute("create-docx", "scripts/generate_docx.py")

        observer.add_message.assert_called_once()
        args = observer.add_message.call_args.args
        assert args[1].value == "skill_artifact"
        assert args[2]["artifacts"][0]["file_name"] == "report.docx"

    def test_execute_does_not_publish_legacy_file_result(self, tmp_path):
        """Test that top-level file fields do not implicitly create artifacts."""
        output_path = tmp_path / "report.docx"
        output_path.write_bytes(b"docx")
        observer = MagicMock()
        tool = RunSkillScriptTool(observer=observer)
        manager = MagicMock()
        manager.run_skill_script.return_value = json.dumps({
            "status": "success",
            "absolute_path": str(output_path),
            "file_name": "report.docx",
            "mime_type": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        })
        manager.load_skill.return_value = {
            "script_outputs": {
                "scripts/generate_docx.py": {
                    "kind": "file",
                    "mime_types": [
                        "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
                    ],
                }
            },
        }
        tool.skill_manager = manager

        tool.execute("create-docx", "scripts/generate_docx.py")

        observer.add_message.assert_not_called()

class TestFileArtifactValidation:
    """Test file artifact validation before publication."""

    SCRIPT_PATH = "scripts/generate_report.py"
    MIME_TYPE = "application/pdf"

    def _manager(self, mime_types=None):
        manager = MagicMock()
        manager.load_skill.return_value = {
            "script_outputs": {
                self.SCRIPT_PATH: {
                    "kind": "file",
                    "mime_types": mime_types or [self.MIME_TYPE],
                }
            }
        }
        return manager

    def _payload(self, artifacts):
        return {
            "status": "success",
            "artifacts": artifacts,
        }

    def _artifact(self, output_path, **overrides):
        artifact = {
            "kind": "file",
            "absolute_path": str(output_path),
            "file_name": "report.pdf",
            "mime_type": self.MIME_TYPE,
            "file_size_bytes": output_path.stat().st_size,
        }
        artifact.update(overrides)
        return artifact

    @pytest.mark.parametrize(
        "overrides",
        [
            {"absolute_path": ""},
            {"absolute_path": None},
            {"file_name": "   "},
            {"file_name": 1},
            {"mime_type": ""},
            {"mime_type": None},
        ],
    )
    def test_extract_file_artifacts_ignores_invalid_string_fields(self, tmp_path, overrides):
        """Test artifact strings must be non-empty strings."""
        output_path = tmp_path / "report.pdf"
        output_path.write_bytes(b"pdf")
        tool = RunSkillScriptTool()

        artifacts = tool._extract_file_artifacts(
            self._manager(),
            "report-skill",
            self.SCRIPT_PATH,
            self._payload([self._artifact(output_path, **overrides)]),
        )

        assert artifacts == []

    @pytest.mark.parametrize("file_size_bytes", [True, "3", -1, None])
    def test_extract_file_artifacts_ignores_invalid_file_size(self, tmp_path, file_size_bytes):
        """Test artifact file size must be a non-negative integer."""
        output_path = tmp_path / "report.pdf"
        output_path.write_bytes(b"pdf")
        tool = RunSkillScriptTool()

        artifacts = tool._extract_file_artifacts(
            self._manager(),
            "report-skill",
            self.SCRIPT_PATH,
            self._payload([self._artifact(output_path, file_size_bytes=file_size_bytes)]),
        )

        assert artifacts == []

    def test_extract_file_artifacts_ignores_missing_file(self, tmp_path):
        """Test artifact paths must resolve to a file."""
        output_path = tmp_path / "report.pdf"
        missing_path = tmp_path / "missing.pdf"
        output_path.write_bytes(b"pdf")
        tool = RunSkillScriptTool()

        artifacts = tool._extract_file_artifacts(
            self._manager(),
            "report-skill",
            self.SCRIPT_PATH,
            self._payload([self._artifact(output_path, absolute_path=str(missing_path))]),
        )

        assert artifacts == []

    def test_extract_file_artifacts_warns_and_ignores_size_mismatch(self, tmp_path, caplog):
        """Test artifacts with mismatched file sizes are rejected."""
        output_path = tmp_path / "report.pdf"
        output_path.write_bytes(b"pdf")
        tool = RunSkillScriptTool()

        with caplog.at_level(logging.WARNING, logger="nexent.core.tools.run_skill_script_tool"):
            artifacts = tool._extract_file_artifacts(
                self._manager(),
                "report-skill",
                self.SCRIPT_PATH,
                self._payload([self._artifact(output_path, file_size_bytes=4)]),
            )

        assert artifacts == []
        assert "Ignoring skill artifact with mismatched file size skill=report-skill" in caplog.text
        assert str(output_path) in caplog.text

    def test_extract_file_artifacts_warns_and_ignores_undeclared_mime_type(self, tmp_path, caplog):
        """Test artifacts with undeclared MIME types are rejected."""
        output_path = tmp_path / "report.pdf"
        output_path.write_bytes(b"pdf")
        tool = RunSkillScriptTool()

        with caplog.at_level(logging.WARNING, logger="nexent.core.tools.run_skill_script_tool"):
            artifacts = tool._extract_file_artifacts(
                self._manager(),
                "report-skill",
                self.SCRIPT_PATH,
                self._payload([self._artifact(output_path, mime_type="text/plain")]),
            )

        assert artifacts == []
        assert "Ignoring undeclared skill artifact MIME type skill=report-skill mime_type=text/plain" in caplog.text


class TestModuleFunctions:
    """Test module-level tool functions."""

    def test_uncached_run_skill_script_tool_creates_instance(self):
        """Test _uncached_run_skill_script_tool creates instance."""
        tool = _uncached_run_skill_script_tool("/path/to/skills", agent_id=1, tenant_id="t1")
        assert tool is not None
        assert isinstance(tool, RunSkillScriptTool)
        assert tool.local_skills_dir == "/path/to/skills"
        assert tool.agent_id == 1
        assert tool.tenant_id == "t1"

    def test_forward_delegates_to_execute(self, temp_skills_dir):
        """Test forward method delegates to execute."""
        tool = RunSkillScriptTool(local_skills_dir=temp_skills_dir)
        mock_manager = MagicMock()
        mock_manager.run_skill_script.return_value = "OK"
        tool.skill_manager = mock_manager

        result = tool.forward("test-skill", "script.py")
        assert mock_manager.run_skill_script.called
