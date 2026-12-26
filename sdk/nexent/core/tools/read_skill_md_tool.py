# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Skill markdown reading tool."""
import logging
import os
import re
from pathlib import Path
from typing import Callable, Optional, Tuple

from smolagents.tools import Tool

logger = logging.getLogger(__name__)

_SUPPORTED_ENCODINGS = ("utf-8-sig", "gb18030")


def _read_text_file(file_path: str) -> str:
    """Read text using strict, deterministic encoding fallbacks.

    UTF-8 is preferred for skill files. GB18030 is the fallback because it is a
    superset of GBK and GB2312. Decoding remains strict so unsupported or
    corrupted input is reported instead of being replaced silently.
    """
    with open(file_path, "rb") as file:
        data = file.read()

    decode_errors = []
    for encoding in _SUPPORTED_ENCODINGS:
        try:
            return data.decode(encoding, errors="strict")
        except UnicodeDecodeError as exc:
            decode_errors.append(exc)

    attempted_encodings = ", ".join(_SUPPORTED_ENCODINGS)
    raise UnicodeError(
        f"Unable to decode '{file_path}' using supported encodings: {attempted_encodings}"
    ) from decode_errors[-1]


class ReadSkillMdTool(Tool):
    """Tool for reading skill markdown files."""

    name = "read_skill_md"
    description = "Read a skill execution guide and optional files from the tenant-scoped skill directory."
    inputs = {
        "skill_name": {"type": "string", "description": "Name of the skill to read."},
        "additional_files": {
            "type": "array",
            "description": "Optional additional files relative to the skill root.",
            "nullable": True,
        },
    }
    output_type = "string"

    def __init__(
        self,
        local_skills_dir: Optional[str] = None,
        agent_id: Optional[int] = None,
        tenant_id: Optional[str] = None,
        version_no: int = 0,
        authorized_skill_names: Optional[list[str]] = None,
        isolated_skills_root: bool = False,
        skill_id_by_name: Optional[dict[str, str | int]] = None,
        shared_config_skill_names: Optional[list[str]] = None,
        prepare_skill: Callable[[str], None] | None = None,
    ):
        """Initialize the tool with local skills directory and agent context.

        Args:
            local_skills_dir: Path to local skills storage.
            agent_id: Agent ID for filtering available skills in error messages.
            tenant_id: Tenant ID for filtering available skills in error messages.
            version_no: Version number for filtering available skills.
        """
        super().__init__()
        self.skill_manager = None
        self.prepare_skill = prepare_skill
        self.local_skills_dir = local_skills_dir
        self.agent_id = agent_id
        self.tenant_id = tenant_id
        self.version_no = version_no
        self.isolated_skills_root = isolated_skills_root
        self.skill_id_by_name = dict(skill_id_by_name or {})
        self.shared_config_skill_names = frozenset(shared_config_skill_names or [])
        self.authorized_skill_names = (
            frozenset(authorized_skill_names) if authorized_skill_names is not None else None
        )

    def _get_skill_manager(self):
        """Lazy load skill manager."""
        if self.skill_manager is None:
            if self.isolated_skills_root:
                from nexent.skills.skill_manager import SkillManager
                manager = object.__new__(SkillManager)
                manager.base_skills_dir = os.path.abspath(self.local_skills_dir)
                manager._initialized = True
                self.skill_manager = manager
            else:
                from nexent.skills import SkillManager
                self.skill_manager = SkillManager(self.local_skills_dir)
        return self.skill_manager

    def _strip_frontmatter(self, content: str) -> str:
        """Strip YAML frontmatter from markdown content.

        Args:
            content: Raw file content

        Returns:
            Content with frontmatter removed
        """
        pattern = r'^---\s*\n.*?\n---\s*\n'
        return re.sub(pattern, '', content, count=1, flags=re.DOTALL)

    def _read_skill_file(self, skill_dir: str, file_path: str, *, protect_config: bool = False) -> Tuple[str, bool]:
        """Read a file from skill directory.

        Args:
            skill_dir: Root directory of the skill
            file_path: Relative path to the file

        Returns:
            Tuple of (file content, success flag)
        """
        # Handle file_path with or without .md extension
        possible_paths = [
            file_path,
            file_path + ".md",
            file_path.lstrip("/"),
            file_path.lstrip("/") + ".md"
        ]

        for path in possible_paths:
            full_path = os.path.join(skill_dir, path)
            if self.authorized_skill_names is not None:
                if not Path(full_path).resolve().is_relative_to(Path(skill_dir).resolve()):
                    return "File access is not authorized", False
            if protect_config and str(Path(full_path).resolve()).casefold() == str(
                (Path(skill_dir) / "config" / "config.yaml").resolve(),
            ).casefold():
                return "File access is not authorized", False
            if os.path.exists(full_path):
                content = _read_text_file(full_path)
                # Strip frontmatter if it's a markdown file
                if full_path.endswith('.md'):
                    content = self._strip_frontmatter(content)
                return content, True

        return f"File not found: {file_path}", False

    def execute(self, skill_name: str, *additional_files: str) -> str:
        """Read skill markdown files.

        Args:
            skill_name: Name of the skill. If empty, reads directly from local_skills_dir.
            *additional_files: Optional additional files to read. If skill_name is empty,
                this is treated as the file path directly. If skill_name is non-empty:
                - If empty, reads SKILL.md by default.
                - If non-empty, only reads specified files (SKILL.md is NOT read by default
                unless explicitly included in the list).

        Returns:
            Combined markdown content
        """
        try:
            if self.authorized_skill_names is not None and skill_name not in self.authorized_skill_names:
                return "Skill access is not authorized"
            if self.prepare_skill is not None:
                self.prepare_skill(skill_name)
            manager = self._get_skill_manager()

            # If skill_name is empty, read directly from local_skills_dir
            if not skill_name:
                return self._read_direct_file(additional_files)

            skill = manager.load_skill(skill_name, tenant_id=self.tenant_id)

            if not skill:
                return f"Skill not found: {skill_name}"

            # Get skill directory (local path)
            local_path = manager.resolve_skill_dir(
                skill_name, tenant_id=self.tenant_id
            )
            if not os.path.exists(local_path):
                return f"Skill directory not found: {skill_name}"

            result_parts = []
            guide_read = not additional_files

            # If no additional_files specified, read SKILL.md by default
            if not additional_files:
                skill_md_content, found = self._read_skill_file(local_path, "SKILL.md")
                if not found:
                    return f"SKILL.md not found in skill: {skill_name}\n{skill_md_content}"
                result_parts.append(skill_md_content)
            else:
                # Additional files provided - only read those files, not SKILL.md by default
                for file_path in additional_files:
                    file_content, found = self._read_skill_file(
                        local_path, file_path, protect_config=skill_name in self.shared_config_skill_names,
                    )
                    if found:
                        if file_path == "SKILL.md":
                            guide_read = True
                        result_parts.append(f"\n\n---\n\n## {file_path}\n\n")
                        result_parts.append(file_content)
                    else:
                        result_parts.append(f"\n\n[Warning: {file_path} not found]\n")

            skill_id = self.skill_id_by_name.get(skill_name)
            if guide_read and skill_id is not None:
                try:
                    from nexent.monitor.skill_usage import observe_skill_usage
                    observe_skill_usage(skill_id, skill_name, "guide_read")
                except Exception as error:
                    logger.warning("Skill monitoring failed after guide read error=%s", type(error).__name__)
            return ''.join(result_parts)

        except Exception as e:
            logger.error(f"Failed to read skill markdown: {e}")
            return f"Error reading skill: {str(e)}"

    def forward(
        self,
        skill_name: str,
        additional_files: Optional[list[str]] = None,
    ) -> str:
        """Read tenant-scoped skill guidance."""
        return self.execute(skill_name, *(additional_files or []))

    def _read_direct_file(self, path_parts: tuple) -> str:
        """Read a file directly from local_skills_dir.

        Args:
            path_parts: Tuple of path components. If empty, reads SKILL.md from root.

        Returns:
            File content or error message
        """
        manager = self._get_skill_manager()

        if not path_parts:
            # No path specified, try to read SKILL.md from root
            file_path = "SKILL.md"
        else:
            file_path = "/".join(path_parts)

        full_path = os.path.join(
            manager.resolve_tenant_dir(tenant_id=self.tenant_id), file_path
        )
        if not os.path.exists(full_path):
            return f"File not found: {file_path}"

        try:
            content = _read_text_file(full_path)
            # Strip frontmatter if it's a markdown file
            if full_path.endswith('.md'):
                content = self._strip_frontmatter(content)
            return content
        except Exception as e:
            logger.error(f"Failed to read file {full_path}: {e}")
            return f"[Error] Failed to read '{file_path}': {e}"


def _uncached_read_skill_md_tool(
    local_skills_dir: Optional[str] = None,
    agent_id: Optional[int] = None,
    tenant_id: Optional[str] = None,
    version_no: int = 0,
) -> ReadSkillMdTool:
    """Get or create the skill md tool instance.

    Args:
        local_skills_dir: Path to local skills storage.
        agent_id: Agent ID for filtering available skills in error messages.
        tenant_id: Tenant ID for filtering available skills in error messages.
        version_no: Version number for filtering available skills.

    Returns:
        Tool instance cached by tenant_id for tenant isolation.
    """
    return ReadSkillMdTool(local_skills_dir, agent_id, tenant_id, version_no)


def _read_skill_md_without_context(skill_name: str, additional_files: Optional[list[str]] = None) -> str:
    """Read skill files for execution guidance.

    Reads skill files from the skill root directory. Behavior depends on whether
    additional_files is provided:

    - If skill_name is empty: reads directly from local_skills_dir root.
      additional_files is treated as the file path. If empty, reads SKILL.md from root.
    - If skill_name is non-empty and additional_files is empty: reads SKILL.md by default
    - If skill_name is non-empty and additional_files is provided: only reads the specified
      files (SKILL.md is NOT included by default unless explicitly listed)

    Use this tool to load the execution guide for a skill when you need to understand
    how to handle a specific task that matches the skill's purpose.

    Args:
        skill_name: Name of the skill (e.g., "code-reviewer"). If empty, reads directly
            from local_skills_dir root.
        additional_files: Optional list of specific files to read. When provided, only
            reads these files (SKILL.md is not automatically included). Examples:
            - ["examples.md"] - reads only examples.md
            - ["SKILL.md", "examples.md"] - reads both files
            - ["reference/api_doc"] - reads specific reference file

    Returns:
        Combined markdown content from the requested files

    Examples:
        # Default: reads SKILL.md
        read_skill_md("code-reviewer")

        # Only reads specified files (SKILL.md NOT included by default)
        read_skill_md("code-reviewer", ["examples.md"])
        read_skill_md("code-reviewer", ["SKILL.md", "examples.md"])

        # Read directly from local_skills_dir (skill_name is empty)
        read_skill_md("")  # reads SKILL.md from root
        read_skill_md("", ["my-file.txt"])  # reads my-file.txt from root
    """
    tool_instance = _uncached_read_skill_md_tool()
    files = additional_files or []
    return tool_instance.execute(skill_name, *files)
