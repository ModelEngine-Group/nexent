# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Load authorized skill snapshots with Jiuwen's native skill rail."""

import logging
from pathlib import Path

from openjiuwen.core.single_agent.skills.skill_manager import Skill
from openjiuwen.harness.rails.skills.skill_use_rail import SkillUseRail
from openjiuwen.harness.prompts.builder import PromptSection
from openjiuwen.harness.prompts.sections import SectionName
from openjiuwen.harness.prompts.sections.skills import build_skill_line, build_skill_lines

from nexent.core.prompts import load_prompt, render_prompt_text


logger = logging.getLogger(__name__)


class NexentSkillRail(SkillUseRail):
    """Keep native skill discovery/prompt lifecycle without adding host shell tools."""

    def __init__(self, directories: list[str], names: list[str], *, authorized_by_root=None,
                 skill_name_to_id=None, skill_tools=None, catalog=None):
        super().__init__(directories, enabled_skills=names, skill_mode="all", include_tools=False, enable_cache=False)
        self._roots = tuple(Path(directory).resolve() for directory in directories)
        self._names = frozenset(names)
        self._skill_name_to_id = dict(skill_name_to_id or {})
        self._skill_tools = dict(skill_tools or {})
        self._catalog = catalog
        authorization = authorized_by_root if authorized_by_root is not None else {
            directory: names for directory in directories
        }
        self._authorized_by_root = {Path(root).resolve(): frozenset(allowed) for root, allowed in authorization.items()}

    def init(self, agent):
        # Authorized Nexent read/run handlers are already native abilities.
        # The upstream init would additionally register an unscoped skill tool.
        self.system_prompt_builder = agent.system_prompt_builder
        self.attachment_manager = agent.prompt_attachment_manager

    async def _prepare_skills(self):
        if self._catalog is None:
            await super()._prepare_skills()
            return
        self.skills = [Skill(name=name, description=description, directory=path)
                       for name, (path, description) in sorted(self._catalog.items())]

    def _build_skills_snapshot_signature(self):
        if self._catalog is None:
            return super()._build_skills_snapshot_signature()
        return tuple((str(path), 0.0) for path, _ in self._catalog.values())

    def _build_skills_section(self, skills=None, query=None):
        """Use the native skill list with the registered Nexent tool names only."""
        selected = self._apply_skill_budget(self.skills if skills is None else skills, query)
        if not selected:
            return None
        language = self.system_prompt_builder.language
        prompts = load_prompt("zh" if language == "cn" else "en", "cores/jiuwen/chat")
        guidance = [render_prompt_text(prompts[key], {"tool_name": name})
                    for key, name in self._skill_tools.items()]
        lines = build_skill_lines([build_skill_line(index=index, skill_name=skill.name,
                                                   description=skill.description, language=language)
                                   for index, skill in enumerate(selected)])
        title = "## 可用技能" if language == "cn" else "## Available skills"
        return PromptSection(name=SectionName.SKILLS, content={language: "\n\n".join([title, *guidance, lines])},
                             priority=40, category="skills")

    async def _read_skill_text(self, path: Path, *, head=None, metadata_only=False):
        path = path.resolve()
        if path.name != "SKILL.md" or path.parent.name not in self._names:
            raise PermissionError("Skill is outside the authorized snapshot")
        if not any(path.is_relative_to(root) and path.parent.name in allowed
                   for root, allowed in self._authorized_by_root.items()):
            raise PermissionError("Skill path escapes the authorized snapshot")
        text = path.read_text(encoding="utf-8-sig")
        if head is not None:
            return "\n".join(text.splitlines()[:head])
        if metadata_only:
            return text
        try:
            from nexent.monitor.skill_usage import observe_skill_usage
            observe_skill_usage(self._skill_name_to_id.get(path.parent.name), path.parent.name, "guide_read")
        except Exception as error:
            logger.warning("Skill monitoring failed after Jiuwen guide read error=%s", type(error).__name__)
        return text

    async def _load_yaml(self, path: Path):
        # Jiuwen retries a catalog lookup with the full file for long front matter.
        text = await self._read_skill_text(path, metadata_only=True)
        return self._split_front_matter(text) or (None, text)
