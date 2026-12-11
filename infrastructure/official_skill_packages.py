# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Read the bundled single-tool Skill declarations for Creator recommendations."""

from pathlib import Path
from zipfile import BadZipFile, ZipFile

OFFICIAL_SINGLE_TOOL_PACKAGES = frozenset({
    "analyze-image", "analyze-text-file", "run-shell-ssh", "search-datamate", "search-dify",
    "search-idata", "search-knowledge-base", "search-web-exa", "search-web-linkup", "search-web-tavily",
})
_MAX_MANIFEST_BYTES = 128 * 1024


def read_official_declaration(directory, name):
    """Read only the bounded root manifest of a bundled archive."""
    if name not in OFFICIAL_SINGLE_TOOL_PACKAGES or not directory:
        return None
    archive = Path(directory) / f"{name}.zip"
    if archive.is_symlink():
        return None
    from nexent.skills.skill_loader import SkillLoader

    member = f"{name}/SKILL.md"
    try:
        with ZipFile(archive) as package:
            manifests = [item for item in package.infolist() if item.filename == member]
            if len(manifests) != 1 or manifests[0].file_size > _MAX_MANIFEST_BYTES:
                return None
            with package.open(manifests[0]) as file:
                raw = file.read(_MAX_MANIFEST_BYTES + 1)
        if len(raw) > _MAX_MANIFEST_BYTES:
            return None
        manifest = SkillLoader.parse(raw.decode("utf-8-sig"))
    except (OSError, BadZipFile, ValueError, RuntimeError):
        return None
    tool = declared_official_tool(manifest, name)
    if tool is None:
        return None
    return {"declared_tool_name": tool, "description": manifest.get("description", "")}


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
