# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Bind request-local Skill config paths to the configured tenant volume."""

from contracts.constants.environment import CONTAINER_SKILLS_PATH

from infrastructure.skill_local_config import SkillConfigPaths as _SkillConfigPaths


class SkillConfigPaths(_SkillConfigPaths):
    def __init__(self, local_dir: str | None):
        super().__init__(local_dir, allowed_root=CONTAINER_SKILLS_PATH)
