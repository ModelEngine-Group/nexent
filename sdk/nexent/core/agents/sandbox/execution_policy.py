# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Classify trusted tool bindings without changing their authorization."""

import logging
from collections.abc import Sequence
from enum import Enum
from typing import Any


logger = logging.getLogger(__name__)


class RemoteIsolationUnavailableError(PermissionError):
    """The current remote transport cannot prove the isolation required by Runtime."""


def check_remote_isolation(required: bool) -> None:
    """Require isolation proof before dispatch through an unverified transport."""
    if required:
        logger.warning("event=remote_execution_denied reason=isolation_unverified")
        raise RemoteIsolationUnavailableError("Remote execution refused because isolation cannot be verified")


class ExecutionType(str, Enum):
    DIRECT = "DIRECT"
    SANDBOX = "SANDBOX"
    EXTERNAL = "EXTERNAL"


OFFICIAL_FASTPATH_TOOL_CLASSES = (
    "KnowledgeBaseSearchTool",
    "ReadSkillMdTool",
    "ReadSkillConfigTool",
    "AidpSearchTool",
)


def classify_tool_execution(
    configuration: Any,
    tool: Any,
    *,
    direct_classes: Sequence[str] = OFFICIAL_FASTPATH_TOOL_CLASSES,
    verified_remote_binding: Any = None,
) -> ExecutionType:
    """Use the concrete tool identity; default to isolation for unknown behavior.

    The caller passes a remote binding only after verifying the actual transport.
    Neither a model's tool name nor configuration source establishes remoteness.
    """
    if verified_remote_binding is not None and tool is verified_remote_binding:
        return ExecutionType.EXTERNAL
    if configuration.source not in {"local", "builtin"} or configuration.class_name not in direct_classes:
        return ExecutionType.SANDBOX

    from nexent.core.ext_components.aidp.aidp_search_tool import AidpSearchTool
    from nexent.core.tools.knowledge_base_search_tool import KnowledgeBaseSearchTool
    from nexent.core.tools.read_skill_config_tool import ReadSkillConfigTool
    from nexent.core.tools.read_skill_md_tool import ReadSkillMdTool

    implementations = {
        cls.__name__: cls for cls in (KnowledgeBaseSearchTool, ReadSkillMdTool, ReadSkillConfigTool, AidpSearchTool)
    }
    if type(tool) is implementations.get(configuration.class_name):
        return ExecutionType.DIRECT
    return ExecutionType.SANDBOX


def official_fastpath_tools(
    configurations: Sequence[Any], tools: Sequence[Any], allowed_classes: Sequence[str],
) -> dict[str, Any]:
    """Bind exact official implementations created through trusted factory sources."""
    unknown = set(allowed_classes) - set(OFFICIAL_FASTPATH_TOOL_CLASSES)
    if unknown:
        raise ValueError(f"Unknown official fast-path tool classes: {', '.join(sorted(unknown))}")
    return {
        tool.name: tool
        for config, tool in zip(configurations, tools, strict=True)
        if classify_tool_execution(config, tool, direct_classes=allowed_classes) is ExecutionType.DIRECT
    }
