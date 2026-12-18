# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""File and authorization contracts shared by Management and AgentOS."""

import ast
import hashlib
import re

from pydantic import BaseModel, ConfigDict, Field, PositiveInt, field_validator, model_validator


def script_digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf8")).hexdigest()


def script_path(path: str) -> str:
    if not re.fullmatch(r"scripts/(?:[\w-]+/)*[\w-]+\.py", path):
        raise ValueError("invalid_script_path")
    return path


def check_script(path: str, text: str, *, new=False):
    """Validate source without running it. Runtime isolation remains mandatory."""
    script_path(path)
    if not text.strip():
        raise ValueError("empty_script")
    try:
        tree = ast.parse(text, filename=path)
        compile(tree, path, "exec", dont_inherit=True)
    except (SyntaxError, ValueError) as exc:
        raise ValueError("invalid_script") from exc
    imports = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imports.update(alias.name.split(".")[0] for alias in node.names)
        if isinstance(node, ast.ImportFrom):
            if node.level:
                raise ValueError("unsupported_script_dependency")
            imports.add(node.module.split(".")[0])
        if isinstance(node, ast.Name) and node.id in {"eval", "exec", "__import__", "compile", "open", "input"}:
            raise ValueError("forbidden_script_operation")
    from sys import stdlib_module_names

    if imports - stdlib_module_names or imports & {
        "sys", "os", "socket", "subprocess", "urllib", "http", "ctypes", "importlib", "shutil",
        "multiprocessing", "pickle", "runpy", "pty", "code", "builtins", "posix", "pathlib",
    }:
        raise ValueError("unsupported_script_dependency")
    if new and ("argparse" not in imports or "json" not in imports or not any(
        isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == "add_argument"
        and any(isinstance(a, ast.Constant) and a.value == "--data" for a in n.args) for n in ast.walk(tree)
    )):
        raise ValueError("invalid_script_cli")


class SkillDraft(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    name: str
    description: str
    content: str
    tags: list[str] | None = None
    files: dict[str, str] | None = None

    @model_validator(mode="after")
    def validate_bundle(self):
        if not all(s.strip() for s in (self.name, self.description, self.content)):
            raise ValueError("invalid_skill")
        refs = re.findall(r"""<use_script\s+path=["']([^"']+)["']\s*/>""", self.content)
        if self.files is None:
            if refs or self.tags is not None:
                raise ValueError("unexpected_skill_files")
            return self
        if len(self.files) != 1 or set(refs) != set(self.files) or "--data" not in self.content:
            raise ValueError("invalid_script_reference")
        for path, text in self.files.items():
            check_script(path, text, new=True)
        return self


class ScriptGrant(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    binding_id: PositiveInt | None = None
    skill_id: PositiveInt | None = None
    candidate_id: PositiveInt | None = None
    path: str
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")

    _path = field_validator("path")(script_path)

    @model_validator(mode="after")
    def validate_identity(self):
        if (self.skill_id is None) != (self.binding_id is None) or (self.candidate_id is None) == (self.skill_id is None):
            raise ValueError("invalid_script_identity")
        return self
