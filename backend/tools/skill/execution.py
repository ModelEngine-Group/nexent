# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Capture and fingerprint the files in a tenant's configured skill storage."""

import hmac
import json
import os
import stat
import sys
from contextlib import closing
from hashlib import sha256
from pathlib import Path, PureWindowsPath

from contracts.constants import environment
from contracts.errors.exceptions import ValidationError

MAX_SKILL_FILES = 256
MAX_SKILL_BYTES = 16 * 1024 * 1024


def derived_skill_name(name: str, candidate_id: int, binding_id: int) -> str:
    """Use the exact proposed publication name during replay and adoption."""
    suffix = f"-e{candidate_id}-{binding_id}"
    return name[:100-len(suffix)] + suffix


def skill_path_segment(value: str) -> str:
    if (not value or value in {".", ".."} or value[-1] in " ." or PureWindowsPath(value).is_reserved()
            or any(char in value for char in '/\\:\x00')):
        raise ValueError("Invalid skill path component")
    return value


def _raise_walk_error(error: OSError) -> None:
    raise error


def skill_source_path(tenant_id: str, name: str) -> Path:
    """Resolve the source location without resolving away links inside a bundle."""
    if not environment.CONTAINER_SKILLS_PATH:
        raise ValueError("Skill storage is not configured")
    root = Path(environment.CONTAINER_SKILLS_PATH).resolve()
    return root / skill_path_segment(tenant_id) / skill_path_segment(name)


def capture_skill_files(tenant_id: str, name: str) -> dict[str, bytes]:
    """Read bounded regular files from one skill without following directory links."""
    return read_skill_directory(skill_source_path(tenant_id, name))


def read_skill_directory(skill: Path) -> dict[str, bytes]:
    """Read an installed or staged Skill tree with the runtime bundle limits."""
    if skill.resolve() != skill or not skill.is_dir():
        raise ValueError("Skill directory is unavailable")

    open_files = _open_skill_files_linux if sys.platform == "linux" else _open_skill_files
    files: dict[str, bytes] = {}
    remaining = MAX_SKILL_BYTES
    with closing(open_files(skill)) as entries:
        for name, stream in entries:
            if len(files) >= MAX_SKILL_FILES:
                raise ValueError("Unsupported skill bundle")
            content = stream.read(remaining + 1)
            remaining -= len(content)
            if remaining < 0:
                raise ValueError("Skill bundle exceeds the file size limit")
            files[name] = content
    if "SKILL.md" not in files:
        raise ValueError("Skill guide is unavailable")
    return files


def _open_skill_files(skill: Path):
    for directory, subdirs, filenames in os.walk(skill, onerror=_raise_walk_error):
        current = Path(directory)
        for component in [*subdirs, *filenames]:
            path = current / skill_path_segment(component)
            if path.is_symlink() or path.resolve() != path:
                raise ValueError("Skill bundle contains a link")
        for filename in filenames:
            path = current / filename
            if not path.is_file():
                raise ValueError("Unsupported skill bundle")
            with path.open("rb") as stream:
                yield path.relative_to(skill).as_posix(), stream


def _open_skill_files_linux(skill: Path):
    # Check and open entries relative to their parent directory without resolving
    # the same ancestors for every file on a shared mount.
    directory_flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    file_flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK

    def walk(directory, prefix):
        subdirs = []
        with os.scandir(directory) as entries:
            for entry in entries:
                name = skill_path_segment(entry.name)
                if entry.is_symlink():
                    raise ValueError("Skill bundle contains a link")
                if entry.is_dir(follow_symlinks=False):
                    subdirs.append(name)
                    continue
                if not entry.is_file(follow_symlinks=False):
                    raise ValueError("Unsupported skill bundle")
                fd = os.open(name, file_flags, dir_fd=directory)
                try:
                    if not stat.S_ISREG(os.fstat(fd).st_mode):
                        raise ValueError("Unsupported skill bundle")
                    with open(fd, "rb", closefd=False) as stream:
                        yield prefix + name, stream
                finally:
                    os.close(fd)

        for name in subdirs:
            child = os.open(name, directory_flags, dir_fd=directory)
            try:
                yield from walk(child, prefix + name + "/")
            finally:
                os.close(child)

    root = os.open(skill, directory_flags)
    try:
        yield from walk(root, "")
    finally:
        os.close(root)


def validate_skill_context(context_items, rows) -> None:
    expected = {row["name"]: {"name": row["name"], "description": row["description"]} for row in rows}
    for item in context_items or ():
        if item.get("type") == "skill":
            content = item.get("content")
            if (not isinstance(content, dict) or not isinstance(content.get("name"), str)
                    or content != expected.get(content["name"])):
                raise ValueError("Skill context does not match the authorized binding")


def merge_skill_tool_parameters(tool_id: int, contributions) -> dict:
    """Apply compatible skill overrides and report conflicting values with their sources."""
    values = {}
    sources = {}
    for skill_name, config in contributions:
        for name, value in config.items():
            if name in values and values[name] != value:
                raise ValidationError(
                    f"Skills '{sources[name]}' and '{skill_name}' configure "
                    f"tool ID {tool_id} parameter '{name}' with different values."
                )
            values[name] = value
            sources[name] = skill_name
    return values


def skill_execution_revision(tenant_id: str, agent_id: int, version_no: int,
                             row: dict, files: dict[str, bytes]) -> str:
    """Pin the authorized binding, effective configuration and exact file contents."""
    if not environment.JWT_SECRET:
        raise ValueError("AgentOS signing is not configured")
    key = hmac.digest(environment.JWT_SECRET.encode(), b"nexent/agentos/skill-execution/v1", "sha256")
    hashes = {name: sha256(content).hexdigest() for name, content in files.items()}
    payload = json.dumps([tenant_id, agent_id, version_no, row, hashes], sort_keys=True, separators=(",", ":"))
    return hmac.digest(key, payload.encode(), "sha256").hex()


def model_readable_skill_files(files: dict[str, bytes], *, shared: bool) -> dict[str, bytes]:
    """Use an empty legacy config file when a shared Tool owns the executable parameters."""
    if not shared:
        return files
    return {
        **{name: content for name, content in files.items() if name.casefold() != "config/config.yaml"},
        "config/config.yaml": b"{}\n",
    }


def overlay_skill(row, files, changes, *, candidate_id=None):
    """Copy only the authorized guide; all scripts and other metadata survive."""
    import yaml
    from contracts.evolution_skill import check_script
    from nexent.skills.skill_loader import SkillLoader

    edits = [d for d in changes if d["component"].startswith("skill_") and d["binding_id"] == row["instance_id"]]
    if not edits:
        return files
    text = files["SKILL.md"].decode("utf-8-sig")
    parsed = SkillLoader.parse(text)
    frontmatter, body = SkillLoader._split_frontmatter(text)
    meta = yaml.safe_load(SkillLoader._fix_yaml_frontmatter(frontmatter))
    if parsed["name"] != row["name"]:
        raise ValueError("skill_name_changed")
    files = files.copy()
    for change in edits:
        if change["skill_id"] != row["skill_id"]:
            raise ValueError("skill_binding_changed")
        if change["component"] == "skill_description" and change["field_path"] == "description":
            meta["description"] = change["after"]
        elif change["component"] == "skill_content" and change["field_path"] == "content":
            body = change["after"]
        elif change["component"] == "skill_script":
            path = change["field_path"]
            if files.get(path) != change["before"].encode():
                raise ValueError("skill_script_changed")
            check_script(path, change["after"])
            files[path] = change["after"].encode()
        else:
            raise ValueError("unknown_skill_change")
    if candidate_id is not None:
        meta["name"] = derived_skill_name(row["name"], candidate_id, row["instance_id"])
    header = yaml.safe_dump(meta, allow_unicode=True, sort_keys=False)
    content = f"---\n{header}---\n{body}"
    checked = SkillLoader.parse(content)
    if checked["description"] != meta["description"] or checked["content"] != body.strip():
        raise ValueError("skill_render_mismatch")
    return {**files, "SKILL.md": content.encode()}
