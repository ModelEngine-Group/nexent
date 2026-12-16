# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""
Unit tests for nexent.skills.skill_manager module.
"""
import io
import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import zipfile
import threading
import types
from typing import Any, Dict, List
from unittest.mock import MagicMock, patch

import pytest


class TempSkillDir:
    """Context manager for creating temporary skill directories."""

    def __init__(self):
        self.temp_dir = None
        self.skills_dir = None

    def __enter__(self):
        self.temp_dir = tempfile.mkdtemp(prefix="test_skills_")
        self.skills_dir = os.path.join(self.temp_dir, "skills")
        os.makedirs(self.skills_dir)
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        import shutil

        if self.temp_dir and os.path.exists(self.temp_dir):
            shutil.rmtree(self.temp_dir)

    def create_skill(self, name: str, content: str, subdirs: Dict[str, Any] = None) -> None:
        """Create a skill with given name and content."""
        skill_dir = os.path.join(self.skills_dir, name)
        os.makedirs(skill_dir, exist_ok=True)

        skill_file = os.path.join(skill_dir, "SKILL.md")
        with open(skill_file, "w", encoding="utf-8") as f:
            f.write(content)

        if subdirs:
            for subdir, files in subdirs.items():
                subdir_path = os.path.join(skill_dir, subdir)
                os.makedirs(subdir_path, exist_ok=True)
                if isinstance(files, dict):
                    for filename, file_content in files.items():
                        file_path = os.path.join(subdir_path, filename)
                        os.makedirs(os.path.dirname(file_path), exist_ok=True)
                        with open(file_path, "w", encoding="utf-8") as f:
                            f.write(file_content if isinstance(file_content, str) else str(file_content))
                elif isinstance(files, list):
                    for file_info in files:
                        if isinstance(file_info, dict):
                            filename = file_info.get("name", "script.py")
                            file_content = file_info.get("content", "")
                            file_path = os.path.join(subdir_path, filename)
                            with open(file_path, "w", encoding="utf-8") as f:
                                f.write(file_content)


# Load skill_loader module directly without nexent package imports
import sys
import os
import importlib.util
from unittest.mock import MagicMock

# Mock the nexent.skills package before importing
mock_skills_module = types.ModuleType("nexent.skills")
mock_skills_module.__path__ = [os.path.join(os.path.dirname(__file__), "../../../sdk/nexent/skills")]
nexent_package = types.ModuleType('nexent')
nexent_package.__path__ = [os.path.join(os.path.dirname(__file__), '../../../sdk/nexent')]
nexent_package.skills = mock_skills_module
sys.modules['nexent'] = nexent_package
sys.modules['nexent.skills'] = mock_skills_module

# Load constants first
spec_const = importlib.util.spec_from_file_location(
    "nexent.skills.constants",
    os.path.join(os.path.dirname(__file__), "../../../sdk/nexent/skills/constants.py")
)
module_const = importlib.util.module_from_spec(spec_const)
spec_const.loader.exec_module(module_const)
sys.modules['nexent.skills.constants'] = module_const

# Load skill_loader module
spec_loader = importlib.util.spec_from_file_location(
    "nexent.skills.skill_loader",
    os.path.join(os.path.dirname(__file__), "../../../sdk/nexent/skills/skill_loader.py")
)
module_loader = importlib.util.module_from_spec(spec_loader)
spec_loader.loader.exec_module(module_loader)
sys.modules['nexent.skills.skill_loader'] = module_loader

# Load skill_manager module
spec_manager = importlib.util.spec_from_file_location(
    "nexent.skills.skill_manager",
    os.path.join(os.path.dirname(__file__), "../../../sdk/nexent/skills/skill_manager.py")
)
module_manager = importlib.util.module_from_spec(spec_manager)
spec_manager.loader.exec_module(module_manager)

SkillManager = module_manager.SkillManager
SkillNotFoundError = module_manager.SkillNotFoundError
SkillScriptNotFoundError = module_manager.SkillScriptNotFoundError
SkillLoader = module_loader.SkillLoader
InvalidSkillNameError = sys.modules["nexent.skills.paths"].InvalidSkillNameError
UnsafeSkillPathError = sys.modules["nexent.skills.paths"].UnsafeSkillPathError

@pytest.fixture(autouse=True)
def _reset_skill_manager_singleton():
    """Reset the SkillManager singleton before every test in this module.

    `SkillManager` is implemented as a process-wide singleton in
    sdk/nexent/skills/skill_manager.py. Because the singleton caches its
    configuration on first construction, tests that run sequentially would
    otherwise share state (base_skills_dir / `_initialized`). This fixture
    forces a fresh instance for every test.
    """
    SkillManager._instance = None
    SkillManager._instance_lock = threading.Lock()
    yield


@pytest.fixture(autouse=True)
def _clear_skill_manager_instance_state(request):
    """Drop any per-instance attributes so a fresh singleton is truly empty."""
    instance = getattr(SkillManager, "_instance", None)
    if instance is not None:
        for attr in list(vars(instance).keys()):
            delattr(instance, attr)
    yield



class TestSkillManagerListSkills:
    """Test SkillManager.list_skills method."""

    def test_list_skills_with_valid_skills(self):
        """Test listing skills when directory contains valid skills."""
        with TempSkillDir() as temp:
            temp.create_skill(
                "test-skill",
                """---
name: test-skill
description: A test skill
tags:
  - test
---
# Content
""",
            )

            manager = SkillManager(base_skills_dir=temp.skills_dir)
            result = manager.list_skills(tenant_id=None)

            assert len(result) == 1
            assert result[0]["name"] == "test-skill"
            assert result[0]["description"] == "A test skill"
            assert result[0]["tags"] == ["test"]

    def test_list_skills_ignores_non_directories(self):
        """Test that non-directory items are ignored."""
        with TempSkillDir() as temp:
            # Create a plain file (not a skill directory)
            plain_file = os.path.join(temp.skills_dir, "not_a_skill.txt")
            with open(plain_file, "w") as f:
                f.write("not a skill")

            manager = SkillManager(base_skills_dir=temp.skills_dir)
            result = manager.list_skills(tenant_id=None)
            assert result == []

    def test_list_skills_ignores_dirs_without_skill_file(self):
        """Test that directories without SKILL.md are ignored."""
        with TempSkillDir() as temp:
            # Create a directory without SKILL.md
            empty_dir = os.path.join(temp.skills_dir, "empty-skill")
            os.makedirs(empty_dir)

            manager = SkillManager(base_skills_dir=temp.skills_dir)
            result = manager.list_skills(tenant_id=None)
            assert result == []

class TestSkillManagerLoadSkill:
    """Test SkillManager.load_skill method."""

    def test_load_skill_no_local_dir(self):
        """Test loading skill when base_skills_dir is not configured."""
        # The current implementation surfaces the configuration error via
        # `resolve_tenant_dir`, so callers must wrap the call to detect the
        # "no skills dir" case rather than receiving ``None``.
        SkillManager._instance = None
        SkillManager._instance_lock = threading.Lock()
        manager = SkillManager(base_skills_dir=None)
        with pytest.raises(ValueError, match="base_skills_dir is not configured"):
            manager.load_skill("any-skill", tenant_id=None)


class TestSkillManagerLoadSkillContent:
    """Test SkillManager.load_skill_content method."""

    def test_load_skill_content_success(self):
        """Test successful loading of skill content only."""
        with TempSkillDir() as temp:
            temp.create_skill(
                "content-skill",
                """---
name: content-skill
description: Content test
---
# Actual Content
This is the body.
""",
            )

            manager = SkillManager(base_skills_dir=temp.skills_dir)
            result = manager.load_skill_content("content-skill", tenant_id=None)

            assert result is not None
            assert "Actual Content" in result
            assert "This is the body" in result

    def test_load_skill_content_not_found(self):
        """Test loading content of non-existent skill."""
        with TempSkillDir() as temp:
            manager = SkillManager(base_skills_dir=temp.skills_dir)
            result = manager.load_skill_content("nonexistent", tenant_id=None)
            assert result is None


class TestSkillManagerSaveSkill:
    """Test SkillManager.save_skill method."""

    def test_save_skill_without_name_raises(self):
        """Test that saving skill without name raises ValueError."""
        with TempSkillDir() as temp:
            manager = SkillManager(base_skills_dir=temp.skills_dir)
            skill_data = {
                "description": "No name skill",
                "content": "# Content",
            }

            with pytest.raises(ValueError, match="Skill name is required"):
                manager.save_skill(skill_data, tenant_id=None)

class TestSkillManagerUploadSkillFromFile:
    """Test SkillManager.upload_skill_from_file method."""

    def test_upload_from_md_bytes(self):
        """Test uploading skill from MD bytes."""
        with TempSkillDir() as temp:
            manager = SkillManager(base_skills_dir=temp.skills_dir)
            md_content = b"""---
name: upload-bytes-skill
description: Uploaded from bytes
---
# Content
"""

            result = manager.upload_skill_from_file(md_content, tenant_id=None)

            assert result is not None
            assert result["name"] == "upload-bytes-skill"

    def test_upload_from_md_without_name_raises(self):
        """Test that MD without name and no override raises ValueError."""
        with TempSkillDir() as temp:
            manager = SkillManager(base_skills_dir=temp.skills_dir)
            md_content = """---
description: No name here
---
# Content
"""

            with pytest.raises(ValueError, match="Skill must have 'name' field"):
                manager.upload_skill_from_file(md_content, tenant_id=None)

    def test_upload_from_zip_bytes(self):
        """Test uploading skill from ZIP bytes."""
        with TempSkillDir() as temp:
            manager = SkillManager(base_skills_dir=temp.skills_dir)

            # Create ZIP in memory
            zip_buffer = io.BytesIO()
            with zipfile.ZipFile(zip_buffer, "w", zipfile.ZIP_DEFLATED) as zf:
                zf.writestr("my-zip-skill/SKILL.md", """---
name: my-zip-skill
description: From ZIP
---
# ZIP Content
""")
                zf.writestr("my-zip-skill/scripts/helper.py", "# Helper script\n")

            zip_bytes = zip_buffer.getvalue()
            result = manager.upload_skill_from_file(zip_bytes, tenant_id=None)

            assert result is not None
            assert result["name"] == "my-zip-skill"

            # Verify skill directory contents
            skill_dir = os.path.join(temp.skills_dir, "my-zip-skill")
            assert os.path.exists(os.path.join(skill_dir, "scripts", "helper.py"))

    def test_upload_from_zip_invalid_raises(self):
        """Test that invalid ZIP raises ValueError."""
        with TempSkillDir() as temp:
            manager = SkillManager(base_skills_dir=temp.skills_dir)
            # Create content that looks like ZIP (starts with PK) but is invalid
            invalid_zip = b"PK\x03\x04" + b"This is not a valid ZIP file content"

            with pytest.raises(ValueError, match="Invalid ZIP archive"):
                manager.upload_skill_from_file(invalid_zip, tenant_id=None)

    def test_upload_from_zip_without_skill_md_raises(self):
        """Test that ZIP without SKILL.md raises ValueError."""
        with TempSkillDir() as temp:
            manager = SkillManager(base_skills_dir=temp.skills_dir)

            zip_buffer = io.BytesIO()
            with zipfile.ZipFile(zip_buffer, "w", zipfile.ZIP_DEFLATED) as zf:
                zf.writestr("no-skill/readme.txt", "Just a readme")

            zip_bytes = zip_buffer.getvalue()

            with pytest.raises(ValueError, match="SKILL.md not found"):
                manager.upload_skill_from_file(zip_bytes, tenant_id=None)



class TestSkillManagerGetSkillFileTree:
    """Test SkillManager.get_skill_file_tree method."""

    def test_get_file_tree_nested_dirs(self):
        """Test getting file tree with nested directories."""
        with TempSkillDir() as temp:
            skill_dir = os.path.join(temp.skills_dir, "nested-skill")
            os.makedirs(skill_dir)

            # Create SKILL.md
            with open(os.path.join(skill_dir, "SKILL.md"), "w") as f:
                f.write("---\nname: nested-skill\ndescription: Nested\n---\n# Content\n")

            # Create nested structure
            nested_dir = os.path.join(skill_dir, "data", "configs")
            os.makedirs(nested_dir)
            os.makedirs(os.path.join(nested_dir, "empty"))
            with open(os.path.join(nested_dir, "config.json"), "w") as f:
                f.write('{"key": "value"}')

            manager = SkillManager(base_skills_dir=temp.skills_dir)
            result = manager.get_skill_file_tree("nested-skill", tenant_id=None)

            assert result is not None

            # Navigate to find nested config
            def find_child(node, name):
                for child in node.get("children", []):
                    if child["name"] == name:
                        return child
                return None

            data_node = find_child(result, "data")
            assert result["children"][0] == {"name": "SKILL.md", "type": "file"}
            configs = find_child(data_node, "configs")
            assert configs["children"] == [
                {"name": "config.json", "type": "file"},
                {"name": "empty", "type": "directory", "children": []},
            ]
            assert data_node is not None
            assert data_node["type"] == "directory"


class TestSkillManagerBuildSkillsSummary:
    """Test SkillManager.build_skills_summary method."""

    def test_build_summary_empty(self):
        """Test building summary with no skills."""
        with TempSkillDir() as temp:
            manager = SkillManager(base_skills_dir=temp.skills_dir)
            result = manager.build_skills_summary(tenant_id=None)
            assert result == ""

    def test_build_summary_with_whitelist(self):
        """Test building summary with available_skills whitelist."""
        with TempSkillDir() as temp:
            temp.create_skill(
                "skill-one",
                """---
name: skill-one
description: First
---
# Content
""",
            )
            temp.create_skill(
                "skill-two",
                """---
name: skill-two
description: Second
---
# Content
""",
            )

            manager = SkillManager(base_skills_dir=temp.skills_dir)
            result = manager.build_skills_summary(available_skills=["skill-one"], tenant_id=None)

            assert "<name>skill-one</name>" in result
            assert "<name>skill-two</name>" not in result


class TestSkillManagerGetSkillScripts:
    """Test SkillManager.get_skill_scripts method."""

    def test_get_scripts_success(self):
        """Test getting list of scripts in skill."""
        with TempSkillDir() as temp:
            temp.create_skill(
                "script-skill",
                """---
name: script-skill
description: Scripts test
---
# Content
""",
                subdirs={
                    "scripts": [
                        {"name": "analyze.py", "content": "# Python script"},
                        {"name": "deploy.sh", "content": "# Shell script"},
                        {"name": "readme.txt", "content": "# Not a script"},
                    ],
                },
            )

            manager = SkillManager(base_skills_dir=temp.skills_dir)
            result = manager.get_skill_scripts("script-skill", tenant_id=None)

            assert len(result) == 2
            script_names = [os.path.basename(s) for s in result]
            assert "analyze.py" in script_names
            assert "deploy.sh" in script_names
            assert "readme.txt" not in script_names

    def test_get_scripts_no_scripts_dir(self):
        """Test getting scripts when no scripts directory exists."""
        with TempSkillDir() as temp:
            temp.create_skill(
                "no-scripts",
                """---
name: no-scripts
description: No scripts
---
# Content
""",
            )

            manager = SkillManager(base_skills_dir=temp.skills_dir)
            result = manager.get_skill_scripts("no-scripts", tenant_id=None)
            assert result == []

    def test_get_scripts_not_found(self):
        """Test getting scripts for non-existent skill."""
        with TempSkillDir() as temp:
            manager = SkillManager(base_skills_dir=temp.skills_dir)
            result = manager.get_skill_scripts("nonexistent", tenant_id=None)
            assert result == []


class TestSkillManagerCleanupSkillDirectory:
    """Test SkillManager.cleanup_skill_directory method."""

    def test_cleanup_removes_temp_dirs(self):
        """Test that cleanup removes temp directories."""
        import shutil

        with TempSkillDir() as temp:
            manager = SkillManager(base_skills_dir=temp.skills_dir)

            # Create a fake temp directory matching pattern
            temp_base = tempfile.gettempdir()
            fake_temp = os.path.join(temp_base, f"skill_test-skill_{'fakeid'}")
            os.makedirs(fake_temp, exist_ok=True)
            with open(os.path.join(fake_temp, "test.txt"), "w") as f:
                f.write("temp content")

            manager.cleanup_skill_directory("test-skill", tenant_id=None)

            # Verify temp dir was removed
            assert not os.path.exists(fake_temp)


class TestSkillManagerRunSkillScript:
    """Test SkillManager.run_skill_script method."""

    def test_run_skill_script_rejects_unsupported_resolved_extension(self, mocker):
        manager = SkillManager(base_skills_dir="/tmp/skills")
        mocker.patch.object(
            manager,
            "resolve_skill_script",
            return_value=("/tmp/skills/demo", "/tmp/skills/demo/script.js", "script.js"),
        )

        with pytest.raises(ValueError, match="Unsupported script type: script.js"):
            manager.run_skill_script("demo", "script.js", tenant_id=None)

    def test_run_skill_script_not_found_raises(self):
        """Test running script in non-existent skill raises SkillNotFoundError."""
        with TempSkillDir() as temp:
            manager = SkillManager(base_skills_dir=temp.skills_dir)

            with pytest.raises(SkillNotFoundError, match="not found"):
                manager.run_skill_script("nonexistent", "scripts/test.py", tenant_id=None)

    def test_run_python_script_uses_isolated_working_directory(self, mocker, tmp_path):
        with TempSkillDir() as temp:
            temp.create_skill(
                "workspace-script-skill",
                """---
name: workspace-script-skill
description: Workspace script
---
# Content
""",
                subdirs={
                    "scripts": [{"name": "write.py", "content": "print('done')"}],
                },
            )
            mock_result = MagicMock(returncode=0, stdout="done", stderr="")
            mock_run = mocker.patch("subprocess.run", return_value=mock_result)
            workspace = tmp_path / "tenant" / "user" / "run"

            manager = SkillManager(base_skills_dir=temp.skills_dir)
            result = manager.run_skill_script(
                "workspace-script-skill",
                "scripts/write.py",
                tenant_id=None,
                working_directory=str(workspace),
            )

            assert result == "done"
            assert mock_run.call_args.kwargs["cwd"] == str(workspace)
            assert mock_run.call_args.kwargs["env"]["NEXENT_WORKSPACE"] == str(workspace)

    def test_run_shell_script_exports_run_workspace(self, mocker, tmp_path):
        working_directory = tmp_path / "user" / "run"
        mock_result = MagicMock(returncode=0, stdout="done", stderr="")
        run = mocker.patch("subprocess.run", return_value=mock_result)
        manager = SkillManager(base_skills_dir=str(tmp_path / "skills"))

        result = manager._run_shell_script(
            "/skills/scripts/create.sh",
            None,
            working_directory=str(working_directory),
        )

        assert result == "done"
        assert working_directory.is_dir()
        assert run.call_args.kwargs["cwd"] == str(working_directory)
        assert run.call_args.kwargs["env"]["NEXENT_WORKSPACE"] == str(working_directory)

    def test_run_unsupported_script_type_raises(self):
        """Test running unsupported script type raises ValueError."""
        with TempSkillDir() as temp:
            temp.create_skill(
                "unsupported-skill",
                """---
name: unsupported-skill
description: Unsupported
---
# Content
""",
                subdirs={
                    "scripts": [{"name": "script.js", "content": "// JS"}],
                },
            )

            manager = SkillManager(base_skills_dir=temp.skills_dir)

            with pytest.raises(ValueError, match="Unsupported script type"):
                manager.run_skill_script("unsupported-skill", "scripts/script.js", tenant_id=None)



class TestSkillManagerEdgeCases:
    """Test edge cases for SkillManager."""

    def test_load_skill_from_corrupted_file(self):
        """Test loading skill with corrupted content."""
        with TempSkillDir() as temp:
            skill_dir = os.path.join(temp.skills_dir, "corrupted")
            os.makedirs(skill_dir)
            skill_file = os.path.join(skill_dir, "SKILL.md")
            with open(skill_file, "w", encoding="utf-8") as f:
                f.write("not valid yaml frontmatter at all")

            manager = SkillManager(base_skills_dir=temp.skills_dir)

            # Should not raise, just skip the skill
            skills = manager.list_skills(tenant_id=None)
            assert len(skills) == 0

    def test_delete_skill_with_nested_content(self):
        """Test deleting skill with nested directory structure."""
        with TempSkillDir() as temp:
            temp.create_skill(
                "nested-delete",
                """---
name: nested-delete
description: Nested delete test
---
# Content
""",
                subdirs={
                    "data": {
                        "configs": {"app.json": '{"key": "value"}'},
                    },
                },
            )

            manager = SkillManager(base_skills_dir=temp.skills_dir)
            result = manager.delete_skill("nested-delete", tenant_id=None)

            assert result is True
            skill_dir = os.path.join(temp.skills_dir, "nested-delete")
            assert not os.path.exists(skill_dir)

    def test_upload_zip_unknown_skill_name_none_raises(self):
        """Test that ZIP with None skill_name raises ValueError."""
        with TempSkillDir() as temp:
            manager = SkillManager(base_skills_dir=temp.skills_dir)

            # Create ZIP without any folder name hint
            zip_buffer = io.BytesIO()
            with zipfile.ZipFile(zip_buffer, "w", zipfile.ZIP_DEFLATED) as zf:
                zf.writestr("SKILL.md", """---
name: SKILL
description: No folder
---
# Content
""")

            zip_bytes = zip_buffer.getvalue()

            with pytest.raises(ValueError, match="Skill name is required"):
                manager.upload_skill_from_file(zip_bytes, skill_name=None, tenant_id=None)

class TestSkillManagerAddToTree:
    """Test SkillManager._add_to_tree method."""

    def test_add_to_tree_skips_duplicate_same_type(self):
        """Test that duplicate entries with same type are skipped."""
        manager = SkillManager()
        node = {"name": "root", "type": "directory", "children": [{"name": "dup", "type": "file", "children": []}]}

        manager._add_to_tree(node, ["dup"], is_directory=False)

        assert len(node["children"]) == 1

    def test_add_to_tree_empty_parts(self):
        """Test that empty parts list does nothing."""
        manager = SkillManager()
        node = {"name": "root", "type": "directory", "children": []}

        manager._add_to_tree(node, [], is_directory=False)

        assert len(node["children"]) == 0


class TestSkillManagerDeleteSkillErrorHandling:
    """Test SkillManager.delete_skill error handling."""

    def test_delete_skill_with_os_error(self, mocker):
        """Test deleting skill when os.error occurs."""
        import shutil

        with TempSkillDir() as temp:
            temp.create_skill(
                "delete-error",
                """---
name: delete-error
description: Delete error test
---
# Content
""",
            )

            skill_dir = os.path.join(temp.skills_dir, "delete-error")

            # Mock at module level where skill_manager imports it
            original_rmtree = shutil.rmtree
            def mock_rmtree(path, **kwargs):
                if path == skill_dir:
                    raise OSError("Permission denied")
                original_rmtree(path, **kwargs)

            mocker.patch("shutil.rmtree", side_effect=mock_rmtree)

            manager = SkillManager(base_skills_dir=temp.skills_dir)
            result = manager.delete_skill("delete-error", tenant_id=None)

            # Should still return True (idempotent behavior)
            assert result is True




class TestSkillManagerRunSkillScriptErrorHandling:
    """Test SkillManager.run_skill_script error handling."""

    def test_run_python_script_timeout(self, mocker):
        """Test running Python script that times out."""
        import subprocess

        with TempSkillDir() as temp:
            temp.create_skill(
                "timeout-skill",
                """---
name: timeout-skill
description: Timeout test
---
# Content
""",
                subdirs={
                    "scripts": [{"name": "slow.py", "content": "import time; time.sleep(1000)"}],
                },
            )

            mocker.patch("subprocess.run", side_effect=subprocess.TimeoutExpired("cmd", 300))

            manager = SkillManager(base_skills_dir=temp.skills_dir)

            with pytest.raises(TimeoutError, match="timed out"):
                manager.run_skill_script("timeout-skill", "scripts/slow.py", tenant_id=None)

    def test_run_python_script_other_exception(self, mocker):
        """Test running Python script with unexpected exception."""
        with TempSkillDir() as temp:
            temp.create_skill(
                "except-skill",
                """---
name: except-skill
description: Exception test
---
# Content
""",
                subdirs={
                    "scripts": [{"name": "crash.py", "content": "raise RuntimeError"}],
                },
            )

            mocker.patch("subprocess.run", side_effect=RuntimeError("Unexpected"))

            manager = SkillManager(base_skills_dir=temp.skills_dir)

            with pytest.raises(RuntimeError, match="Unexpected"):
                manager.run_skill_script("except-skill", "scripts/crash.py", tenant_id=None)

    def test_run_shell_script_timeout(self, mocker):
        """Test running shell script that times out."""
        import subprocess

        with TempSkillDir() as temp:
            temp.create_skill(
                "sh-timeout-skill",
                """---
name: sh-timeout-skill
description: Shell timeout test
---
# Content
""",
                subdirs={
                    "scripts": [{"name": "slow.sh", "content": "#!/bin/bash\nsleep 1000"}],
                },
            )

            mocker.patch("subprocess.run", side_effect=subprocess.TimeoutExpired("cmd", 300))

            manager = SkillManager(base_skills_dir=temp.skills_dir)

            with pytest.raises(TimeoutError, match="timed out"):
                manager.run_skill_script("sh-timeout-skill", "scripts/slow.sh", tenant_id=None)

    def test_run_shell_script_error_returns_json(self, mocker):
        """Test running shell script that returns error code."""
        with TempSkillDir() as temp:
            temp.create_skill(
                "sh-error-skill",
                """---
name: sh-error-skill
description: Shell error test
---
# Content
""",
                subdirs={
                    "scripts": [{"name": "fail.sh", "content": "#!/bin/bash\nexit 1"}],
                },
            )

            mock_result = MagicMock()
            mock_result.returncode = 1
            mock_result.stdout = "partial output"
            mock_result.stderr = "Shell error"

            mocker.patch("subprocess.run", return_value=mock_result)

            manager = SkillManager(base_skills_dir=temp.skills_dir)
            result = manager.run_skill_script("sh-error-skill", "scripts/fail.sh", tenant_id=None)

            parsed = json.loads(result)
            assert "error" in parsed



class TestSkillManagerListSkillsErrorHandling:
    """Test SkillManager.list_skills error handling."""

    def test_list_skills_with_os_error(self, mocker):
        """Test listing skills when os.listdir raises OSError."""
        with TempSkillDir() as temp:
            mocker.patch("os.listdir", side_effect=OSError("Permission denied"))

            manager = SkillManager(base_skills_dir=temp.skills_dir)
            result = manager.list_skills(tenant_id=None)

            # Should return empty list and log error
            assert result == []

    def test_list_skills_with_load_error(self, mocker):
        """Test listing skills when loading a skill raises exception."""
        with TempSkillDir() as temp:
            temp.create_skill(
                "load-error-skill",
                """---
name: load-error-skill
description: Test
---
# Content
""",
            )

            mocker.patch.object(
                module_manager.SkillManager,
                "load_skill",
                side_effect=Exception("Load failed")
            )

            manager = SkillManager(base_skills_dir=temp.skills_dir)
            result = manager.list_skills(tenant_id=None)

            # Should skip the failing skill
            assert result == []


class TestSkillManagerUploadSkillEnhanced:
    """Enhanced tests for SkillManager.upload_skill_from_file."""

    def test_upload_zip_parse_exception_raised(self):
        """Test ZIP with invalid SKILL.md content raises ValueError."""
        with TempSkillDir() as temp:
            manager = SkillManager(base_skills_dir=temp.skills_dir)

            zip_buffer = io.BytesIO()
            with zipfile.ZipFile(zip_buffer, "w", zipfile.ZIP_DEFLATED) as zf:
                zf.writestr("bad-skill/SKILL.md", """---
name: bad-skill
---
invalid: !!python/object/apply:os.system
""")

            zip_bytes = zip_buffer.getvalue()

            with pytest.raises(ValueError, match="Failed to parse SKILL.md"):
                manager.upload_skill_from_file(zip_bytes, tenant_id=None)



class TestSkillManagerErrorHandlingEnhanced:
    """Enhanced error handling tests for SkillManager."""

    def test_run_shell_script_other_exception(self, mocker):
        """Test shell script with unexpected exception propagates."""
        with TempSkillDir() as temp:
            temp.create_skill(
                "sh-except-skill",
                """---
name: sh-except-skill
description: Shell exception test
---
# Content
""",
                subdirs={
                    "scripts": [{"name": "except.sh", "content": "#!/bin/bash\nthrow"}],
                },
            )

            mocker.patch("subprocess.run", side_effect=RuntimeError("Unexpected shell error"))

            manager = SkillManager(base_skills_dir=temp.skills_dir)

            with pytest.raises(RuntimeError, match="Unexpected shell error"):
                manager.run_skill_script("sh-except-skill", "scripts/except.sh", tenant_id=None)


class TestSkillManagerZipPathSecurity:
    """Regression tests for path traversal in SDK ZIP extraction."""

    @staticmethod
    def _archive_with_traversal() -> bytes:
        archive = io.BytesIO()
        with zipfile.ZipFile(archive, "w") as zf:
            zf.writestr(
                "safe-skill/SKILL.md",
                "---\nname: safe-skill\ndescription: safe\n---\n",
            )
            zf.writestr("../../escape.txt", "escaped")
        return archive.getvalue()

    def test_upload_zip_rejects_traversal_before_writing(self):
        with TempSkillDir() as temp:
            manager = SkillManager(base_skills_dir=temp.skills_dir)

            with pytest.raises(UnsafeSkillPathError, match="Unsafe local skill path"):
                manager.upload_skill_from_file(
                    self._archive_with_traversal(),
                    file_type="zip",
                    tenant_id=None,
                )

            assert not os.path.exists(os.path.join(temp.temp_dir, "escape.txt"))
            assert not os.path.exists(os.path.join(temp.skills_dir, "safe-skill"))

    def test_update_zip_rejects_traversal_before_writing(self):
        with TempSkillDir() as temp:
            manager = SkillManager(base_skills_dir=temp.skills_dir)
            manager.save_skill(
                {"name": "safe-skill", "description": "safe", "content": "original"},
                tenant_id=None,
            )

            with pytest.raises(UnsafeSkillPathError, match="Unsafe local skill path"):
                manager.update_skill_from_file(
                    self._archive_with_traversal(),
                    "safe-skill",
                    file_type="zip",
                    tenant_id=None,
                )

            assert not os.path.exists(os.path.join(temp.temp_dir, "escape.txt"))
            loaded = manager.load_skill("safe-skill", tenant_id=None)
            assert loaded["content"] == "original"



class TestSkillManagerUploadZipEdgeCases:
    """Test ZIP upload edge cases."""

    def test_upload_zip_with_yaml_parse_error(self):
        """Test ZIP upload when SKILL.md has invalid YAML uses regex fallback."""
        with TempSkillDir() as temp:
            manager = SkillManager(base_skills_dir=temp.skills_dir)

            zip_buffer = io.BytesIO()
            with zipfile.ZipFile(zip_buffer, "w", zipfile.ZIP_DEFLATED) as zf:
                zf.writestr("bad-yaml-skill/SKILL.md", """---
name: bad-yaml-skill
description: >
invalid yaml content that should fail: [this
---
# Content
""")

            zip_bytes = zip_buffer.getvalue()
            # skill_loader uses regex fallback when YAML parse fails, so it may still succeed
            result = manager.upload_skill_from_file(zip_bytes, tenant_id=None)
            # If fallback parsing works, description may be empty
            assert result is not None
            assert result["name"] == "bad-yaml-skill"

class TestSkillManagerSaveSkillExtraFiles:
    """Test save_skill with extra files."""

    def test_save_skill_with_files(self):
        """Test saving skill with additional files."""
        with TempSkillDir() as temp:
            manager = SkillManager(base_skills_dir=temp.skills_dir)
            skill_data = {
                "name": "files-skill",
                "description": "With extra files",
                "content": "# Main content",
                "files": [
                    {"path": "config.json", "content": '{"setting": true}'},
                    {"path": "scripts/helper.py", "content": "# Helper"},
                ]
            }

            result = manager.save_skill(skill_data, tenant_id=None)

            assert result is not None
            skill_dir = os.path.join(temp.skills_dir, "files-skill")
            assert os.path.exists(os.path.join(skill_dir, "config.json"))
            assert os.path.exists(os.path.join(skill_dir, "scripts", "helper.py"))

    def test_save_skill_validates_extra_files_before_writing(self):
        """Reject an escaping extra file before creating the skill directory."""
        with TempSkillDir() as temp:
            manager = SkillManager(base_skills_dir=temp.skills_dir)
            skill_data = {
                "name": "unsafe-skill",
                "description": "Unsafe extra file",
                "content": "# Content",
                "files": [{"path": "../outside.txt", "content": "escaped"}],
            }

            with pytest.raises(UnsafeSkillPathError, match="Unsafe local skill path"):
                manager.save_skill(skill_data, tenant_id=None)

            assert not os.path.exists(os.path.join(temp.skills_dir, "unsafe-skill"))
            assert not os.path.exists(os.path.join(temp.skills_dir, "outside.txt"))

    def test_save_skill_rechecks_extra_file_containment_before_open(self, mocker, tmp_path):
        """UT-SDK-DPR-011: Reject a redirected extra file during skill save."""
        manager = SkillManager(base_skills_dir=str(tmp_path))
        skill_dir = tmp_path / "safe-skill"
        initial_path = skill_dir / "nested" / "file.txt"
        outside_path = tmp_path.parent / "outside.txt"
        mocker.patch.object(
            manager,
            "_resolve_skill_file_path",
            side_effect=[str(initial_path), str(initial_path), str(outside_path)],
        )

        with pytest.raises(ValueError, match="file_path resolves outside the skill directory"):
            manager.save_skill(
                {
                    "name": "safe-skill",
                    "description": "safe",
                    "content": "# Safe skill",
                    "files": [{"path": "nested/file.txt", "content": "content"}],
                },
                tenant_id=None,
            )

        assert not outside_path.exists()

    def test_save_skill_skips_skill_md_in_files(self):
        """Test that SKILL.md in files list is skipped."""
        with TempSkillDir() as temp:
            manager = SkillManager(base_skills_dir=temp.skills_dir)
            skill_data = {
                "name": "skip-md-skill",
                "description": "Skip SKILL.md",
                "content": "# Content",
                "files": [
                    {"path": "SKILL.md", "content": "# Should be skipped"},
                ]
            }

            result = manager.save_skill(skill_data, tenant_id=None)

            assert result is not None
            skill_dir = os.path.join(temp.skills_dir, "skip-md-skill")
            md_path = os.path.join(skill_dir, "SKILL.md")
            # Should only have one SKILL.md (the one created by save_skill)
            with open(md_path, "r") as f:
                content = f.read()
                assert "# Should be skipped" not in content


class TestSkillManagerUpdateSkillEdgeCases:
    """Test update_skill_from_file edge cases."""

    def test_update_skill_md_from_bytes(self):
        """Test updating skill with MD as bytes."""
        with TempSkillDir() as temp:
            manager = SkillManager(base_skills_dir=temp.skills_dir)

            temp.create_skill(
                "bytes-update-skill",
                """---
name: bytes-update-skill
description: Original
---
# Original
""",
            )

            new_content = b"""---
name: bytes-update-skill
description: Updated from bytes
---
# Updated
"""
            result = manager.update_skill_from_file(new_content, "bytes-update-skill", tenant_id=None)

            assert result is not None
            assert result["description"] == "Updated from bytes"

    def test_update_skill_zip_skill_disappears_between_calls(self, mocker):
        """If load_skill returns None on the second call inside _update_skill_from_zip, raise."""
        with TempSkillDir() as temp:
            manager = SkillManager(base_skills_dir=temp.skills_dir)

            temp.create_skill(
                "disappear-update",
                """---
name: disappear-update
description: Original
---
# Original
""",
            )

            # First call (in update_skill_from_file) returns the skill,
            # second call (in _update_skill_from_zip) returns None.
            existing = manager.load_skill("disappear-update", tenant_id=None)
            call_count = {"n": 0}

            def fake_load_skill(name, *, tenant_id=None):
                call_count["n"] += 1
                if call_count["n"] >= 2:
                    return None
                return existing

            mocker.patch.object(manager, "load_skill", side_effect=fake_load_skill)

            zip_buffer = io.BytesIO()
            with zipfile.ZipFile(zip_buffer, "w", zipfile.ZIP_DEFLATED) as zf:
                zf.writestr("disappear-update/SKILL.md", """---
name: disappear-update
description: Disappear
---
# Updated
""")

            zip_bytes = zip_buffer.getvalue()
            with pytest.raises(ValueError, match="Skill not found"):
                manager.update_skill_from_file(
                    zip_bytes, "disappear-update", file_type="zip", tenant_id=None)



class TestSkillManagerDeleteSkillAdditional:
    """Additional tests for delete_skill."""

    def test_delete_skill_non_existent_returns_true(self):
        """Test deleting non-existent skill still returns True."""
        with TempSkillDir() as temp:
            manager = SkillManager(base_skills_dir=temp.skills_dir)
            result = manager.delete_skill("never-existed", tenant_id=None)
            assert result is True



class TestSkillManagerRunSkillScriptAdditional:
    """Additional tests for run_skill_script."""

    def test_run_script_python_exception_json_error(self, mocker):
        """Test that Python script errors return JSON with error field."""
        with TempSkillDir() as temp:
            temp.create_skill(
                "py-err-skill",
                """---
name: py-err-skill
description: Python error test
---
# Content
""",
                subdirs={
                    "scripts": [{"name": "error.py", "content": "raise ValueError('test')"}],
                },
            )

            mock_result = MagicMock()
            mock_result.returncode = 1
            mock_result.stdout = "partial output"
            mock_result.stderr = "Traceback"

            mocker.patch("subprocess.run", return_value=mock_result)

            manager = SkillManager(base_skills_dir=temp.skills_dir)
            result = manager.run_skill_script("py-err-skill", "scripts/error.py", tenant_id=None)

            parsed = json.loads(result)
            assert "error" in parsed








class TestSkillManagerUpdateSkillNotFound:
    """Test update when skill does not exist."""

    def test_update_skill_zip_not_found_raises(self):
        """Test updating non-existent skill with ZIP raises ValueError."""
        with TempSkillDir() as temp:
            manager = SkillManager(base_skills_dir=temp.skills_dir)

            zip_buffer = io.BytesIO()
            with zipfile.ZipFile(zip_buffer, "w", zipfile.ZIP_DEFLATED) as zf:
                zf.writestr("nonexistent/SKILL.md", """---
name: nonexistent
description: Test
---
# Content
""")

            zip_bytes = zip_buffer.getvalue()

            with pytest.raises(ValueError, match="Skill not found"):
                manager.update_skill_from_file(zip_bytes, "nonexistent", tenant_id=None)


class TestSkillManagerBuildSummaryNoneValues:
    """Test build_skills_summary with None values."""

    def test_build_summary_none_description_escaped(self):
        """Test that None description is handled in escape_xml."""
        with TempSkillDir() as temp:
            manager = SkillManager(base_skills_dir=temp.skills_dir)

            # Create skill with description that might parse as None
            skill_dir = os.path.join(temp.skills_dir, "none-desc-skill")
            os.makedirs(skill_dir)
            with open(os.path.join(skill_dir, "SKILL.md"), "w") as f:
                f.write("---\nname: none-desc-skill\ndescription:\n---\n# Content\n")

            result = manager.build_skills_summary(tenant_id=None)

            assert "<name>none-desc-skill</name>" in result


class TestSkillManagerGetSkillFileTreeNonExistent:
    """Test get_skill_file_tree edge cases."""

    def test_get_file_tree_returns_none_when_skill_load_fails(self, mocker):
        """When load_skill returns None (e.g. dir vanishes), get_skill_file_tree returns None.

        The legacy version of this test faked ``os.path.exists`` so the first
        ``load_skill`` call succeeded but later calls inside
        ``get_skill_file_tree`` saw the missing directory. The current
        implementation only consults the filesystem for SKILL.md - there is no
        cached loader - so once the directory is gone, ``load_skill`` returns
        None and ``get_skill_file_tree`` mirrors that. This test pins the
        current behaviour.
        """
        with TempSkillDir() as temp:
            temp.create_skill(
                "phantom-dir-skill",
                """---
name: phantom-dir-skill
description: Phantom dir
---
# Content
""",
            )

            manager = SkillManager(base_skills_dir=temp.skills_dir)

            # Pretend every filesystem lookup returns False to simulate the
            # skill directory being deleted underneath the manager.
            mocker.patch("os.path.exists", return_value=False)
            loaded = manager.load_skill("phantom-dir-skill", tenant_id=None)
            assert loaded is None

            result = manager.get_skill_file_tree("phantom-dir-skill", tenant_id=None)
            assert result is None



            # File should be removed
            # Note: This test may be platform-dependent


class TestSkillManagerRunSkillScriptPathSafety:
    """Additional tests for run_skill_script."""

    def test_run_unsupported_script_type_raises(self):
        """Test running script with unsupported extension raises ValueError."""
        with TempSkillDir() as temp:
            temp.create_skill(
                "unsupported-skill",
                """---
name: unsupported-skill
description: Unsupported
---
# Content
""",
                subdirs={
                    "scripts": [{"name": "script.js", "content": "// JS"}],
                },
            )

            manager = SkillManager(base_skills_dir=temp.skills_dir)

            with pytest.raises(ValueError, match="Unsupported script type"):
                manager.run_skill_script("unsupported-skill", "scripts/script.js", tenant_id=None)

    def _create_run_script_skill(self, temp):
        """Helper to build a skill that hosts a Python script under scripts/."""
        temp.create_skill(
            "rel-path-skill",
            """---
name: rel-path-skill
description: Relative-path resolution test
---
# Content
""",
            subdirs={
                "scripts": [{"name": "hello.py", "content": "print('hi')"}],
            },
        )

    def test_run_skill_script_resolves_relative_to_skill_root(self, mocker):
        """The script_path must resolve relative to the skill root, not CWD."""
        with TempSkillDir() as temp:
            self._create_run_script_skill(temp)

            mock_result = MagicMock()
            mock_result.returncode = 0
            mock_result.stdout = "ok"
            mock_result.stderr = ""
            mock_sleep = mocker.patch("subprocess.run", return_value=mock_result)

            cwd = os.path.join(temp.skills_dir, "rel-path-skill", "scripts")
            old_cwd = os.getcwd()
            try:
                os.chdir(cwd)
                manager = SkillManager(base_skills_dir=temp.skills_dir)
                # Bare relative path from the SKILL.md body, no extension.
                result = manager.run_skill_script("rel-path-skill", "scripts/hello", tenant_id=None)
            finally:
                os.chdir(old_cwd)

            assert result == "ok"
            # subprocess.run should have been invoked against the skill-root
            # path, regardless of the caller's CWD.
            called_script = mock_sleep.call_args[0][0][1]
            assert called_script.endswith(os.path.join("rel-path-skill", "scripts", "hello.py"))
            # Verify path is correctly resolved to skill root (not relative to CWD)
            # The path should contain the full skill name with scripts subdirectory
            skill_root_path = os.path.join(temp.skills_dir, "rel-path-skill")
            assert os.path.abspath(called_script).startswith(os.path.abspath(skill_root_path))

    def test_run_skill_script_accepts_dot_slash_prefix(self, mocker):
        """Paths beginning with './' should resolve identically to bare paths."""
        with TempSkillDir() as temp:
            self._create_run_script_skill(temp)

            mock_result = MagicMock()
            mock_result.returncode = 0
            mock_result.stdout = "out"
            mock_result.stderr = ""
            mock_sleep = mocker.patch("subprocess.run", return_value=mock_result)

            manager = SkillManager(base_skills_dir=temp.skills_dir)
            result = manager.run_skill_script(
                "rel-path-skill", "./scripts/hello.py", tenant_id=None)

            assert result == "out"
            called_script = mock_sleep.call_args[0][0][1]
            assert called_script.endswith(os.path.join("rel-path-skill", "scripts", "hello.py"))

    def test_run_skill_script_strips_surrounding_quotes(self, mocker):
        """Paths pulled from backticks/fences may arrive wrapped in quotes."""
        with TempSkillDir() as temp:
            self._create_run_script_skill(temp)

            mock_result = MagicMock()
            mock_result.returncode = 0
            mock_result.stdout = "out"
            mock_result.stderr = ""
            mock_sleep = mocker.patch("subprocess.run", return_value=mock_result)

            manager = SkillManager(base_skills_dir=temp.skills_dir)
            result = manager.run_skill_script(
                "rel-path-skill", '"scripts/hello.py"', tenant_id=None)

            assert result == "out"
            called_script = mock_sleep.call_args[0][0][1]
            assert called_script.endswith(os.path.join("rel-path-skill", "scripts", "hello.py"))

    def test_run_skill_script_missing_script_message_lists_available(self):
        """When the script cannot be found, the error message lists available scripts."""
        with TempSkillDir() as temp:
            self._create_run_script_skill(temp)

            manager = SkillManager(base_skills_dir=temp.skills_dir)
            with pytest.raises(SkillScriptNotFoundError) as excinfo:
                manager.run_skill_script("rel-path-skill", "scripts/missing.py", tenant_id=None)

            message = excinfo.value.message
            # The error message must explain what the platform tried to do.
            assert "scripts/missing.py" in message
            assert "skill root" in message
            assert "tried" in message
            # And list the script we *did* create so the caller can correct itself.
            assert "scripts/hello.py" in message

class TestSkillManagerListSkillsNonExistentDir:
    """Test list_skills when directory doesn't exist."""

    def test_list_skills_nonexistent_base_dir(self):
        """Test listing skills when base_skills_dir doesn't exist."""
        manager = SkillManager(base_skills_dir="/nonexistent/path/to/skills")
        result = manager.list_skills(tenant_id=None)
        assert result == []


class TestSkillManagerLoadSkillContent:
    """Test load_skill_content edge cases."""

    def test_load_skill_content_with_valid_skill(self):
        """Test loading content of valid skill."""
        with TempSkillDir() as temp:
            temp.create_skill(
                "content-test",
                """---
name: content-test
description: Content test
---
# Actual Content
This is the body.
""",
            )

            manager = SkillManager(base_skills_dir=temp.skills_dir)
            result = manager.load_skill_content("content-test", tenant_id=None)

            assert result is not None
            assert "Actual Content" in result
            assert "This is the body" in result



class TestSkillManagerRunScriptNoneAndFallbacks:
    """Cover run_skill_script edge cases: None path, fall-back miss, extensions."""

    def test_run_skill_script_with_none_script_path(self, mocker):
        """Passing script_path=None should produce a meaningful error message."""
        with TempSkillDir() as temp:
            temp.create_skill(
                "none-path-skill",
                """---
name: none-path-skill
description: None script_path test
---
# Content
""",
                subdirs={
                    "scripts": [{"name": "x.py", "content": "print('x')"}],
                },
            )

            manager = SkillManager(base_skills_dir=temp.skills_dir)

            with pytest.raises(SkillScriptNotFoundError) as excinfo:
                manager.run_skill_script("none-path-skill", None, tenant_id=None)

            # The friendly error should reference the skill root and available scripts.
            assert "none-path-skill" in excinfo.value.message
            assert "scripts/x.py" in excinfo.value.message

    def test_run_skill_script_no_extension_no_fallback(self):
        """Without an extension and no .py/.sh fall-back, raise SkillScriptNotFoundError."""
        with TempSkillDir() as temp:
            temp.create_skill(
                "no-fallback-skill",
                """---
name: no-fallback-skill
description: No fallback test
---
# Content
""",
                subdirs={
                    "scripts": [{"name": "real.py", "content": "print('hi')"}],
                },
            )

            manager = SkillManager(base_skills_dir=temp.skills_dir)

            with pytest.raises(SkillScriptNotFoundError) as excinfo:
                # "scripts/totally_missing" has no extension and no fall-back.
                manager.run_skill_script("no-fallback-skill", "scripts/totally_missing", tenant_id=None)

            # The fall-back-missed branch message must appear.
            assert "no .py/.sh fall-back matched" in excinfo.value.message

class TestSkillManagerUpdateFromBytesIO:
    """Cover update_skill_from_file when file_content is a BytesIO object."""

    def test_update_skill_zip_with_bytesio(self):
        """Update via ZIP passed as BytesIO."""
        with TempSkillDir() as temp:
            manager = SkillManager(base_skills_dir=temp.skills_dir)

            temp.create_skill(
                "bytesio-zip-update",
                """---
name: bytesio-zip-update
description: Original
---
# Original
""",
            )

            zip_buffer = io.BytesIO()
            with zipfile.ZipFile(zip_buffer, "w", zipfile.ZIP_DEFLATED) as zf:
                zf.writestr("bytesio-zip-update/SKILL.md", """---
name: bytesio-zip-update
description: BytesIO ZIP updated
---
# Updated
""")
                zf.writestr("bytesio-zip-update/scripts/added.py", "# Added\n")

            zip_buffer.seek(0)
            result = manager.update_skill_from_file(zip_buffer, "bytesio-zip-update", tenant_id=None)

            assert result is not None
            assert result["description"] == "BytesIO ZIP updated"


class TestSkillManagerUploadZipEdgeCoverage:
    """Cover ZIP upload internal branches (dir entries, deep nesting, fallback)."""

    def test_upload_zip_skips_directory_entries(self):
        """ZIP containing directory placeholders (ending with '/') must be skipped."""
        with TempSkillDir() as temp:
            manager = SkillManager(base_skills_dir=temp.skills_dir)

            zip_buffer = io.BytesIO()
            with zipfile.ZipFile(zip_buffer, "w", zipfile.ZIP_DEFLATED) as zf:
                # zipfile.ZipFile can write directory entries when an explicit name ends with '/'.
                zi = zipfile.ZipInfo("dir-entries-skill/data/")
                zi.external_attr = 0x10  # directory flag
                zf.writestr(zi, "")
                zf.writestr("dir-entries-skill/SKILL.md", """---
name: dir-entries-skill
description: dir entries
---
# Content
""")

            zip_bytes = zip_buffer.getvalue()
            result = manager.upload_skill_from_file(zip_bytes, tenant_id=None)

            assert result is not None
            assert result["name"] == "dir-entries-skill"


class TestSkillManagerCleanupDirectoryPaths:
    """Cover cleanup_skill_directory branches for both file and directory paths."""

    def test_cleanup_handles_os_remove_exception(self, mocker):
        """If os.remove itself raises, cleanup logs a warning and continues."""
        with TempSkillDir() as temp:
            manager = SkillManager(base_skills_dir=temp.skills_dir)

            temp_base = tempfile.gettempdir()
            # Use a unique suffix to avoid colliding with leftover artifacts.
            unique_suffix = f"test{mocker.__hash__() % 100000}" if hasattr(mocker, "__hash__") else "testunique"
            fake_path = os.path.join(temp_base, f"skill_osremove-skill_{unique_suffix}")
            with open(fake_path, "w") as f:
                f.write("now-a-file")
            assert os.path.isfile(fake_path)
            try:
                mocker.patch("os.path.isdir", return_value=False)
                mocker.patch("os.remove", side_effect=OSError("access denied"))

                # Should not raise.
                manager.cleanup_skill_directory("osremove-skill", tenant_id=None)
            finally:
                if os.path.exists(fake_path):
                    try:
                        os.remove(fake_path)
                    except OSError:
                        pass


class TestSkillManagerListAvailableScripts:
    """Cover _list_available_scripts internal branches."""

    def test_list_available_scripts_finds_files_at_root(self):
        """Finds .py/.sh files even at the skill root (not just under scripts/)."""
        with TempSkillDir() as temp:
            manager = SkillManager(base_skills_dir=temp.skills_dir)

            skill_dir = os.path.join(temp.skills_dir, "root-scripts-skill")
            os.makedirs(skill_dir)

            with open(os.path.join(skill_dir, "SKILL.md"), "w") as f:
                f.write("---\nname: root-scripts-skill\ndescription: Test\n---\n# Content\n")

            # Script at root, not under scripts/.
            with open(os.path.join(skill_dir, "root_script.py"), "w") as f:
                f.write("# root\n")

            result = manager._list_available_scripts(skill_dir)

            assert "root_script.py" in result



class TestSkillManagerUploadNoNameInFrontmatter:
    """Cover _upload_skill_from_md branch where frontmatter has no name."""

    def test_upload_md_empty_frontmatter_name_raises(self, mocker):
        """When SKILL.md frontmatter parses without a name and no override is given, raise."""
        with TempSkillDir() as temp:
            manager = SkillManager(base_skills_dir=temp.skills_dir)

            # Bypass SkillLoader.parse to simulate a dict that lacks 'name'.
            fake_data = {"description": "No name here"}

            mocker.patch.object(
                module_loader.SkillLoader,
                "parse",
                return_value=fake_data,
            )

            with pytest.raises(ValueError, match="Skill name is required"):
                manager._upload_skill_from_md(b"any content", tenant_id=None)


class TestSkillManagerUpdateZipRootSkillMd:
    """Cover _update_skill_from_zip internal branch when SKILL.md is at ZIP root."""

    def test_update_zip_with_skill_md_at_root(self):
        """SKILL.md placed at ZIP root (parts=['SKILL.md'], len<2) exercises the branch."""
        with TempSkillDir() as temp:
            manager = SkillManager(base_skills_dir=temp.skills_dir)

            temp.create_skill(
                "root-md-update",
                """---
name: root-md-update
description: Original
---
# Original
""",
            )

            zip_buffer = io.BytesIO()
            with zipfile.ZipFile(zip_buffer, "w", zipfile.ZIP_DEFLATED) as zf:
                # SKILL.md directly at root → parts=['SKILL.md'], len(parts)<2.
                zf.writestr("SKILL.md", """---
name: root-md-update
description: Root updated
---
# Root updated
""")
                zf.writestr("extra/data.json", '{"k": "v"}')

            zip_bytes = zip_buffer.getvalue()
            result = manager.update_skill_from_file(zip_bytes, "root-md-update", tenant_id=None)

            assert result is not None
            assert result["description"] == "Root updated"


class TestSkillManagerCleanupSkillDirectoryFileRemoval:
    """Cover cleanup_skill_directory branch when path is a regular file."""

    def test_cleanup_removes_file_path_branch(self):
        """Cleanup hits the os.remove branch when the matched path is a file."""
        with TempSkillDir() as temp:
            manager = SkillManager(base_skills_dir=temp.skills_dir)

            temp_base = tempfile.gettempdir()
            fake_path = os.path.join(temp_base, f"skill_filebranch-skill_abc123")
            with open(fake_path, "w") as f:
                f.write("data")
            assert os.path.isfile(fake_path)

            try:
                manager.cleanup_skill_directory("filebranch-skill", tenant_id=None)
                assert not os.path.exists(fake_path)
            finally:
                if os.path.exists(fake_path):
                    try:
                        os.remove(fake_path)
                    except OSError:
                        pass



class TestSkillManagerAddToTreeTypeConflictBranch:
    """Cover _add_to_tree internal branches: type conflict and dir reuse."""

    def test_add_to_tree_directory_reuse_branch(self):
        """Adding nested path into an existing directory node reuses that node."""
        manager = SkillManager()
        node = {
            "name": "root",
            "type": "directory",
            "children": [
                {"name": "dir1", "type": "directory", "children": []}
            ],
        }

        # Recursing through parts=["dir1", "x.txt"], the first iteration finds dir1.
        manager._add_to_tree(node, ["dir1", "x.txt"], is_directory=False)

        assert len(node["children"]) == 1
        assert node["children"][0]["name"] == "dir1"
        assert node["children"][0]["children"][0]["name"] == "x.txt"

    def test_add_to_tree_type_conflict_skip(self):
        """When a name exists with conflicting type, the second add is skipped."""
        manager = SkillManager()
        node = {
            "name": "root",
            "type": "directory",
            "children": [
                {"name": "shared", "type": "directory", "children": []}
            ],
        }

        # Adding "shared" as a file conflicts with the existing directory.
        manager._add_to_tree(node, ["shared"], is_directory=False)

        # No new file child should be appended.
        assert len(node["children"]) == 1
        assert node["children"][0]["name"] == "shared"
        assert node["children"][0]["type"] == "directory"

    def test_add_to_tree_no_match_in_existing_children(self):
        """Adding a leaf that doesn't match any existing child exercises the loop-no-match branch."""
        manager = SkillManager()
        node = {
            "name": "root",
            "type": "directory",
            "children": [
                {"name": "alpha", "type": "file", "children": []},
                {"name": "beta", "type": "file", "children": []},
            ],
        }

        manager._add_to_tree(node, ["gamma"], is_directory=False)

        names = [c["name"] for c in node["children"]]
        assert "alpha" in names
        assert "beta" in names
        assert "gamma" in names
        assert len(node["children"]) == 3

    def test_add_to_tree_skip_non_directory_child_in_dir_lookup(self):
        """When looking for a directory but the matching child is a file, skip it."""
        manager = SkillManager()
        # "data" exists as a file child, but the lookup wants a directory with that name.
        node = {
            "name": "root",
            "type": "directory",
            "children": [
                {"name": "data", "type": "file", "children": []}
            ],
        }

        # Adding parts=["data", "nested.txt"] should NOT reuse the file child.
        # Instead it must create a new directory "data" alongside the existing file.
        manager._add_to_tree(node, ["data", "nested.txt"], is_directory=False)

        # Both the original file and the new directory should be present.
        names = [c["name"] for c in node["children"]]
        assert "data" in names
        # The new directory is the one with type "directory".
        dir_entries = [c for c in node["children"] if c["name"] == "data" and c["type"] == "directory"]
        assert len(dir_entries) == 1
        assert dir_entries[0]["children"][0]["name"] == "nested.txt"


class TestSkillManagerResolveTenantDir:
    """Cover ``SkillManager.resolve_tenant_dir`` validation branches.

    Targets:
    * line 68-69: ``tenant_id is None`` short-circuit returning the root
    * line 70-71: non-string / whitespace-only ``tenant_id``
    * line 72-73: absolute-path ``tenant_id`` rejection
    * line 75-76: traversal escape via ``os.path.commonpath``
    """

    def test_resolve_tenant_dir_rejects_whitespace_only_tenant(self):
        """Whitespace-only tenant_id must raise ValueError."""
        with TempSkillDir() as temp:
            manager = SkillManager(base_skills_dir=temp.skills_dir)
            with pytest.raises(
                ValueError, match="tenant_id must be a non-empty string or explicit None"
            ):
                manager.resolve_tenant_dir(tenant_id="   ")

    def test_resolve_tenant_dir_rejects_absolute_path(self):
        """Absolute-path tenant_id must raise ValueError."""
        with TempSkillDir() as temp:
            manager = SkillManager(base_skills_dir=temp.skills_dir)
            # Use a platform-appropriate absolute path. On Windows
            # ``/etc/passwd`` is not absolute (no drive), so build one
            # with ``os.path.abspath`` and the platform's root anchor.
            abs_tenant = os.path.abspath(os.sep + "etc" + os.sep + "passwd")
            with pytest.raises(ValueError, match="tenant_id must not be an absolute path"):
                manager.resolve_tenant_dir(tenant_id=abs_tenant)

    def test_resolve_tenant_dir_rejects_traversal_escape(self):
        """tenant_id that resolves outside base_skills_dir must raise ValueError."""
        with TempSkillDir() as temp:
            manager = SkillManager(base_skills_dir=temp.skills_dir)
            with pytest.raises(ValueError, match="tenant_id resolves outside base_skills_dir"):
                manager.resolve_tenant_dir(tenant_id="..")

class TestSkillManagerResolveSkillDir:
    """Cover ``SkillManager.resolve_skill_dir`` validation branches.

    Targets:
    * line 81-82: empty / non-string ``skill_name`` rejection
    * line 83-84: absolute-path ``skill_name`` rejection
    * line 87-88: traversal escape via ``os.path.commonpath``
    """

    def test_resolve_skill_dir_under_tenant(self):
        """With a tenant, the path is base_skills_dir/tenant/skill_name."""
        with TempSkillDir() as temp:
            manager = SkillManager(base_skills_dir=temp.skills_dir)
            result = manager.resolve_skill_dir("my-skill", tenant_id="tenant-a")
            expected = os.path.join(manager.base_skills_dir, "tenant-a", "my-skill")
            assert result == expected

    def test_resolve_skill_dir_rejects_whitespace_skill(self):
        """Whitespace-only skill_name must raise ValueError."""
        with TempSkillDir() as temp:
            manager = SkillManager(base_skills_dir=temp.skills_dir)
            with pytest.raises(
                InvalidSkillNameError, match="Invalid skill name for local file access"
            ):
                manager.resolve_skill_dir("   ", tenant_id=None)

    def test_resolve_skill_dir_rejects_absolute_path(self):
        """Absolute-path skill_name must raise ValueError."""
        with TempSkillDir() as temp:
            manager = SkillManager(base_skills_dir=temp.skills_dir)
            # Use a platform-appropriate absolute path so ``os.path.isabs``
            # returns True on both POSIX and Windows.
            abs_skill = os.path.abspath(os.sep + "etc" + os.sep + "passwd")
            with pytest.raises(InvalidSkillNameError, match="Invalid skill name for local file access"):
                manager.resolve_skill_dir(abs_skill, tenant_id=None)

    def test_resolve_skill_dir_rejects_traversal_escape(self):
        """skill_name that resolves outside the tenant root must raise ValueError."""
        with TempSkillDir() as temp:
            manager = SkillManager(base_skills_dir=temp.skills_dir)
            with pytest.raises(
                InvalidSkillNameError, match="Invalid skill name for local file access"
            ):
                manager.resolve_skill_dir("..", tenant_id=None)

class TestSkillManagerInitDoubleCheckedLocking:
    """Cover the double-checked locking branch in ``SkillManager.__init__``.

    Targets lines 58-60, the second ``hasattr(self, "_initialized")`` check
    that runs **after** acquiring ``_instance_lock``. This branch fires when
    another thread initialised the singleton between the unguarded check on
    line 56 and the lock acquisition on line 58.

    To deterministically reproduce that race we patch the module-level
    ``hasattr`` so the first call returns ``False`` (line 56 fast-path
    miss) and the second call returns ``True`` (line 59 fast-path hit
    after the lock has been taken).
    """

    def test_init_double_check_branch_skips_reassignment(self, mocker):
        """When the second ``hasattr`` returns True, ``base_skills_dir``
        must not be overwritten by the late caller's argument."""
        import builtins as _builtins

        SkillManager._instance = None
        SkillManager._instance_lock = threading.Lock()

        manager = SkillManager(base_skills_dir="/initial/path")

        real_hasattr = _builtins.hasattr
        call_state = {"count": 0}

        def fake_hasattr(obj, name):
            # Track hasattr calls made inside SkillManager.__init__.
            # The very first call (line 56) returns False (allow init),
            # the next call (line 59, inside the lock) returns True
            # (another thread already initialised).
            if obj is manager and name == "_initialized":
                call_state["count"] += 1
                if call_state["count"] == 1:
                    return False
                return True
            return real_hasattr(obj, name)

        mocker.patch("builtins.hasattr", side_effect=fake_hasattr)

        # Second constructor call - the line-59 branch should return
        # before any base_skills_dir assignment runs.
        manager.__init__(base_skills_dir="/late/caller/path")

        # base_skills_dir must still be the value set by the first init,
        # NOT the second caller's "/late/caller/path".
        assert manager.base_skills_dir == os.path.abspath("/initial/path")
        assert call_state["count"] >= 2


class TestSkillManagerResolveSkillFilePathValidation:
    """Exercise file-path guards before any filesystem write occurs."""

    @pytest.mark.parametrize(
        ("file_path", "message"),
        [
            ("bad\x00name.py", "Unsafe local skill path"),
            (os.path.abspath(os.sep + "tmp" + os.sep + "script.py"), "Unsafe local skill path"),
            ("./", "must point to a file"),
        ],
    )
    def test_rejects_invalid_file_paths(self, file_path, message):
        with TempSkillDir() as temp:
            manager = SkillManager(base_skills_dir=temp.skills_dir)
            skill_dir = manager.resolve_skill_dir("demo", tenant_id=None)

            with pytest.raises(ValueError, match=message):
                manager._resolve_skill_file_path(skill_dir, file_path)

    def test_rejects_when_base_skills_dir_is_unconfigured(self):
        manager = SkillManager(base_skills_dir=None)

        with pytest.raises(ValueError, match="base_skills_dir is not configured"):
            manager._resolve_skill_file_path(os.path.abspath("demo"), "script.py")

    def test_rejects_skill_directory_outside_configured_root(self, tmp_path):
        with TempSkillDir() as temp:
            manager = SkillManager(base_skills_dir=temp.skills_dir)
            outside_skill_dir = os.path.join(str(tmp_path), "outside-skill")

            with pytest.raises(ValueError, match="outside the skill directory"):
                manager._resolve_skill_file_path(outside_skill_dir, "script.py")

if __name__ == "__main__":
    pytest.main([__file__, "-v"])
