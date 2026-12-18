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
    if new and ("argparse" not in imports or "json" not in imports or not _reads_json_data(tree)):
        raise ValueError("invalid_script_cli")


def _reads_json_data(tree):
    """Recognize argparse JSON inputs without importing or executing the draft."""
    parsers, namespaces, raw_data = {}, {}, set()
    calls = [node for node in ast.walk(tree) if isinstance(node, ast.Call)]
    assignments = [node for node in ast.walk(tree) if isinstance(node, (ast.Assign, ast.AnnAssign))]

    def loads(node):
        return (isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name)
                and node.value.id == "json" and node.attr == "loads") or (
            isinstance(node, ast.Name) and node.id == "loads"
        )

    for call in calls:
        fn = call.func
        if not (isinstance(fn, ast.Attribute) and fn.attr == "add_argument" and isinstance(fn.value, ast.Name)):
            continue
        if any(isinstance(a, ast.Constant) and a.value == "--data" for a in call.args):
            kwargs = {kw.arg: kw.value for kw in call.keywords}
            dest = kwargs.get("dest", ast.Constant(value="data"))
            if isinstance(dest, ast.Constant):
                parsers[fn.value.id] = (dest.value, loads(kwargs.get("type")))

    def parsed(node):
        if isinstance(node, ast.Name):
            return namespaces.get(node.id)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            fn = node.func
            if fn.attr == "parse_args" and isinstance(fn.value, ast.Name) and not node.args and not node.keywords:
                return parsers.get(fn.value.id)
        return None

    def data(node):
        if isinstance(node, ast.Attribute):
            arg = parsed(node.value)
            if arg and node.attr == arg[0]:
                return arg

    for node in assignments:
        targets = node.targets if isinstance(node, ast.Assign) else [node.target]
        for target in targets:
            if isinstance(target, ast.Name):
                if arg := parsed(node.value):
                    namespaces[target.id] = arg
                if data(node.value):
                    raw_data.add(target.id)
    if any(arg[1] for node in ast.walk(tree) if (arg := data(node))):
        return True
    return any(loads(call.func) and call.args and (
        data(call.args[0]) or isinstance(call.args[0], ast.Name) and call.args[0].id in raw_data
    ) for call in calls)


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
