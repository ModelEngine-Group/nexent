# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Compatibility imports for shared Skill creation output."""

from infrastructure.agent_output.skill_creation import (
    SKILL_FILE_DIRECTIVE_PATTERN as SKILL_FILE_DIRECTIVE_PATTERN,
    _normalize_relative_path as _normalize_relative_path,
    _extract_target_files as _extract_target_files,
    _assemble_draft_content as _assemble_draft_content,
    _decorate_event as _decorate_event,
    _normalize_draft_snapshot as _normalize_draft_snapshot,
    project_creation_events as project_creation_events,
)
