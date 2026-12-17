# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Read trusted bundled Skill dependencies."""

from pathlib import Path
from zipfile import BadZipFile, ZipFile

OFFICIAL_SINGLE_TOOL_PACKAGES = frozenset({
    "analyze-image", "analyze-text-file", "run-shell-ssh", "search-datamate", "search-dify",
    "search-idata", "search-knowledge-base", "search-web-exa", "search-web-linkup", "search-web-tavily",
})
OFFICIAL_EMAIL_PACKAGE = "email-utils"
OFFICIAL_EMAIL_TOOLS = ("get_email", "send_email")
OFFICIAL_TOOL_PACKAGES = OFFICIAL_SINGLE_TOOL_PACKAGES | {OFFICIAL_EMAIL_PACKAGE}
_MAX_MANIFEST_BYTES = 128 * 1024


def is_official_tool_skill(source, name):
    return source == "official" and isinstance(name, str) and name in OFFICIAL_TOOL_PACKAGES


def read_official_declaration(directory, name):
    """Read only the bounded root manifest of a bundled archive."""
    if name not in OFFICIAL_TOOL_PACKAGES or not directory:
        return None
    archive = Path(directory) / f"{name}.zip"
    if archive.is_symlink():
        return None
    from nexent.skills.skill_loader import SkillLoader

    member = f"{name}/SKILL.md"
    try:
        with ZipFile(archive) as package:
            manifests = [
                item for item in package.infolist()
                if item.orig_filename.replace("\\", "/") == member
            ]
            if len(manifests) != 1 or manifests[0].file_size > _MAX_MANIFEST_BYTES:
                return None
            with package.open(manifests[0]) as file:
                raw = file.read(_MAX_MANIFEST_BYTES + 1)
        if len(raw) > _MAX_MANIFEST_BYTES:
            return None
        manifest = SkillLoader.parse(raw.decode("utf-8-sig"))
    except (OSError, BadZipFile, ValueError, RuntimeError):
        return None
    tools = declared_official_tools(manifest, name)
    if not tools:
        return None
    dependencies = ({"declared_tool_names": list(tools)} if name == OFFICIAL_EMAIL_PACKAGE
                    else {"declared_tool_name": tools[0]})
    return {**dependencies, "description": manifest.get("description", "")}


def declared_official_tools(manifest, name):
    if name == OFFICIAL_EMAIL_PACKAGE:
        tools = manifest.get("allowed_tools")
        return OFFICIAL_EMAIL_TOOLS if (
            manifest.get("name") == name and isinstance(tools, list)
            and len(tools) == len(OFFICIAL_EMAIL_TOOLS) and all(tool in tools for tool in OFFICIAL_EMAIL_TOOLS)
        ) else ()
    tool = declared_official_tool(manifest, name)
    return (tool,) if tool else ()


def declared_official_tool(manifest, name):
    tools = manifest.get("allowed_tools")
    if manifest.get("name") != name or not isinstance(tools, list) or len(tools) != 1:
        return None
    if not isinstance(tools[0], str) or not tools[0].strip():
        return None
    return tools[0].strip()


def installed_manifest_exists(directory, name):
    if not directory or not name or name in {".", ".."} or Path(name).name != name or "\\" in name:
        return False
    try:
        root = Path(directory).resolve()
        manifest = (root / name / "SKILL.md").resolve()
        return manifest.is_relative_to(root) and manifest.is_file()
    except (OSError, RuntimeError):
        return False
