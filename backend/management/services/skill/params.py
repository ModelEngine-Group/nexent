# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Skill input schemas, parameter parsing and YAML comment encoding."""

import ast
import io
import json
import logging
import os
import re
import zipfile
from io import StringIO
from typing import Any, Dict, List, Optional, Tuple

from contracts.errors.exceptions import SkillException as SkillException
from infrastructure.skill_yaml import (
    _apply_inline_comment_to_scalar as _apply_inline_comment_to_scalar,
    _comment_from_map_block_header as _comment_from_map_block_header,
    _comment_text_from_token as _comment_text_from_token,
    _commented_tree_to_plain as _commented_tree_to_plain,
    _flatten_ca_comment_to_text as _flatten_ca_comment_to_text,
    _is_before_next_sibling_comment_token as _is_before_next_sibling_comment_token,
    _params_dict_to_storable as _params_dict_to_storable,
    _parse_skill_params_from_config_bytes as _parse_skill_params_from_config_bytes,
    _parse_skill_schema_from_yaml_bytes as _parse_skill_schema_from_yaml_bytes,
    _parse_yaml_fallback_pyyaml as _parse_yaml_fallback_pyyaml,
    _parse_yaml_ruamel_plain as _parse_yaml_ruamel_plain,
    _parse_yaml_with_ruamel_merge_eol_comments as _parse_yaml_with_ruamel_merge_eol_comments,
    _ruamel_tree_to_plain as _ruamel_tree_to_plain,
    _tooltip_for_commented_map_key as _tooltip_for_commented_map_key,
    _tooltip_for_commented_seq_index as _tooltip_for_commented_seq_index,
    _tuple_slot2 as _tuple_slot2,
)
from management.utils.skill_params import split_string_inline_comment, strip_params_comments_for_db
from management.services.skill.files import (
    _normalize_zip_entry_path,
    _read_zip_member,
    _zip_file_list,
)
from nexent.skills.text_codec import decode_skill_text

logger = logging.getLogger(__name__)


def _find_zip_member_config_yaml(
    file_list: List[str],
    preferred_skill_root: Optional[str] = None,
) -> Optional[str]:
    """Return the ZIP entry path for .../config/config.yaml (any depth; filename case-insensitive).

    If preferred_skill_root is set (usually the folder containing SKILL.md, e.g. zip root
    ``my_skill/SKILL.md`` -> ``my_skill``), prefer ``<root>/config/config.yaml``.
    """
    suffix = "/config/config.yaml"
    root_only = "config/config.yaml"
    candidates: List[str] = []
    for name in file_list:
        if name.endswith("/"):
            continue
        norm = _normalize_zip_entry_path(name)
        if not norm:
            continue
        nlow = norm.lower()
        if nlow == root_only or nlow.endswith(suffix):
            candidates.append(name)

    if not candidates:
        return None

    if preferred_skill_root:
        pref = _normalize_zip_entry_path(preferred_skill_root)
        if pref:
            pref_low = pref.lower()
            expected_suffix = f"{pref_low}/config/config.yaml"
            for name in candidates:
                if _normalize_zip_entry_path(name).lower() == expected_suffix:
                    return name
            for name in candidates:
                n = _normalize_zip_entry_path(name).lower()
                if n.startswith(pref_low + "/"):
                    return name

    return candidates[0]


def _get_skill_inputs_from_code(scripts_dir: str) -> List[Dict[str, Any]]:
    """Extract argparse parameters from skill scripts using AST analysis.

    Walks every ``scripts/*.py`` file (skipping ``_*.py``) and uses AST to find
    all ``parser.add_argument(...)`` calls anywhere in the file, including inside
    function bodies and ``if __name__ == "__main__":`` blocks.

    Mirrors ``get_local_tools()`` in tool_configuration_service.py.

    Args:
        scripts_dir: Absolute path to the skill's ``scripts/`` directory.

    Returns:
        List of input parameter dicts with name, type, required, description, default.
    """
    inputs: List[Dict[str, Any]] = []
    seen_names: set = set()

    if not os.path.isdir(scripts_dir):
        return inputs

    for filename in os.listdir(scripts_dir):
        if not filename.endswith(".py") or filename.startswith("_"):
            continue

        script_path = os.path.join(scripts_dir, filename)
        try:
            source = open(script_path, "r", encoding="utf-8").read()
        except (OSError, IOError):
            continue

        try:
            tree = ast.parse(source, filename=filename)
        except SyntaxError:
            continue

        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            if not _is_add_argument_call(node):
                continue

            parsed = _extract_arg_from_add_argument(node)
            if not parsed:
                continue

            param_name = parsed["name"]
            if param_name in ("help", "h") or param_name in seen_names:
                continue
            seen_names.add(param_name)

            inputs.append(
                {
                    "name": param_name,
                    "type": parsed["type"],
                    "required": parsed["required"],
                    "description_en": parsed.get("description_en", ""),
                }
            )

    return inputs


def _is_add_argument_call(node: ast.Call) -> bool:
    """Return True if node is a call to ``<obj>.add_argument(...)``."""
    if not isinstance(node.func, ast.Attribute):
        return False
    if node.func.attr != "add_argument":
        return False
    if isinstance(node.func.value, ast.Name) and node.func.value.id == "parser":
        return True
    if isinstance(node.func.value, ast.Attribute):
        return True
    return False


def _extract_arg_from_add_argument(node: ast.Call) -> Optional[Dict[str, Any]]:
    """Extract parameter metadata from an ``add_argument`` Call AST node."""
    args = node.args
    kwargs = {kw.arg: kw.value for kw in node.keywords}

    # Positional arg 0 = name or first positional arg (--name / name)
    name_node = args[0] if args else kwargs.get("name")
    if name_node is None:
        return None
    param_name = _ast_literal_eval(name_node)
    if not param_name or not isinstance(param_name, str):
        return None

    # --name style
    if param_name.startswith("--"):
        param_name = param_name[2:]
    elif param_name.startswith("-"):
        param_name = param_name[1:]

    # Determine type
    param_type = "string"
    type_node = kwargs.get("type")
    if type_node is not None:
        type_name = _get_type_name(type_node)
        if type_name in ("int", "integer"):
            param_type = "number"
        elif type_name in ("float",):
            param_type = "number"
        elif type_name in ("bool",):
            param_type = "boolean"

    # Description
    help_node = kwargs.get("help")
    description = ""
    if help_node is not None:
        val = _ast_literal_eval(help_node)
        if isinstance(val, str):
            description = val

    # Required / default
    required = False
    default: Any = None

    if kwargs.get("required") is not None:
        req_val = _ast_literal_eval(kwargs["required"])
        if req_val is True:
            required = True

    default_node = kwargs.get("default")
    if default_node is not None:
        default = _ast_literal_eval(default_node)
        if default is None or (isinstance(default, str) and default == ""):
            required = False
        elif not required:
            required = False

    return {
        "name": param_name,
        "type": param_type,
        "required": required,
        "description_en": description,
    }


def _get_type_name(node: ast.AST) -> str:
    """Get the type name string from a type-related AST node."""
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
        return node.func.id
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
        return node.func.attr
    return ""


def _ast_literal_eval(node: ast.AST) -> Any:
    """Safely evaluate a literal AST node (Name, Constant, Str, Num, etc.) to a Python value."""
    if isinstance(node, (ast.Constant, ast.Num)):
        return getattr(node, "value", None)
    if isinstance(node, ast.Str):  # Python < 3.8 compat
        return node.s
    if isinstance(node, ast.Name):
        name = node.id
        if name == "None":
            return None
        if name == "True":
            return True
        if name == "False":
            return False
        return name
    if isinstance(node, (ast.List, ast.Tuple)):
        elts = [_ast_literal_eval(e) for e in node.elts]
        return list(elts) if isinstance(node, ast.List) else tuple(elts)
    if isinstance(node, ast.Dict):
        return {_ast_literal_eval(k): _ast_literal_eval(v) for k, v in node.keys}
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
        val = _ast_literal_eval(node.operand)
        if isinstance(val, (int, float)):
            return -val if isinstance(node.op, ast.USub) else val
    if isinstance(node, ast.BinOp):
        left = _ast_literal_eval(node.left)
        right = _ast_literal_eval(node.right)
        if (
            isinstance(left, str)
            and isinstance(right, str)
            and isinstance(node.op, ast.Add)
        ):
            return left + right
    return None


def _read_params_from_zip_config_yaml(
    zip_bytes: bytes,
    preferred_skill_root: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    """If the archive contains config/config.yaml, read and parse it into params; else None."""
    import zipfile

    zip_stream = io.BytesIO(zip_bytes)
    with zipfile.ZipFile(zip_stream, "r") as zf:
        member = _find_zip_member_config_yaml(
            _zip_file_list(zf),
            preferred_skill_root=preferred_skill_root,
        )
        if not member:
            return None
        raw = _read_zip_member(zf, member)
    params = _parse_skill_params_from_config_bytes(raw)
    logger.info("Loaded skill params from ZIP member %s", member)
    return params


def _find_zip_member_schema_yaml(
    file_list: List[str],
    preferred_skill_root: Optional[str] = None,
) -> Optional[str]:
    """Return the ZIP entry path for .../config/schema.yaml (any depth; case-insensitive)."""
    for entry in file_list:
        norm = _normalize_zip_entry_path(entry)
        # Match .../config/schema.yaml at any depth
        parts = norm.split("/")
        if len(parts) >= 2 and parts[-2] == "config" and parts[-1] == "schema.yaml":
            logger.debug(
                "[schema] Found schema.yaml via config/ prefix match: %s", entry
            )
            return entry
        # Fallback: if preferred_root is given, also check <root>/config/schema.yaml
        if (
            preferred_skill_root
            and norm == f"{preferred_skill_root}/config/schema.yaml"
        ):
            logger.debug(
                "[schema] Found schema.yaml via preferred_root match: %s", entry
            )
            return entry
    logger.debug(
        "[schema] No schema.yaml found in ZIP entries (preferred_root=%s, entry_count=%d)",
        preferred_skill_root,
        len(file_list),
    )
    return None


def _read_schema_yaml_from_zip(
    zip_bytes: bytes,
    preferred_skill_root: Optional[str] = None,
) -> Optional[List[Dict[str, Any]]]:
    """If the archive contains config/schema.yaml, parse it into List[SkillParam]; else None."""
    import zipfile

    zip_stream = io.BytesIO(zip_bytes)
    with zipfile.ZipFile(zip_stream, "r") as zf:
        member = _find_zip_member_schema_yaml(
            _zip_file_list(zf),
            preferred_skill_root=preferred_skill_root,
        )
        if not member:
            return None
        raw = _read_zip_member(zf, member)
    parsed = _parse_skill_schema_from_yaml_bytes(raw)
    if not parsed:
        logger.debug("[schema] Parsed result is empty from ZIP member %s", member)
    return parsed


def _get_skill_inputs_from_zip(
    zip_bytes: bytes,
    preferred_skill_root: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """Extract argparse parameters from scripts/*.py inside a ZIP archive.

    Mirrors ``_get_skill_inputs_from_code`` but reads from ZIP bytes instead of filesystem.

    Args:
        zip_bytes: ZIP archive content.
        preferred_skill_root: Preferred folder name inside ZIP containing scripts/.

    Returns:
        List of input parameter dicts with name, type, required, description, default.
    """
    zip_stream = io.BytesIO(zip_bytes)
    inputs: List[Dict[str, Any]] = []
    seen_names: set = set()

    try:
        with zipfile.ZipFile(zip_stream, "r") as zf:
            file_list = _zip_file_list(zf)
            scripts_root = preferred_skill_root or ""

            for member in file_list:
                normalized = member.replace("\\", "/").strip()
                if (
                    not normalized.endswith(".py")
                    or "/_" in normalized
                    or normalized.endswith("/_")
                ):
                    continue
                if not normalized.startswith(scripts_root + "/scripts/"):
                    if scripts_root:
                        continue
                    parts = normalized.split("/")
                    if len(parts) < 2 or parts[-2] != "scripts":
                        continue

                try:
                    source = decode_skill_text(_read_zip_member(zf, member))
                except (OSError, UnicodeDecodeError):
                    continue

                try:
                    tree = ast.parse(source, filename=member)
                except SyntaxError:
                    continue

                for node in ast.walk(tree):
                    if not isinstance(node, ast.Call):
                        continue
                    if not _is_add_argument_call(node):
                        continue
                    parsed = _extract_arg_from_add_argument(node)
                    if not parsed:
                        continue
                    param_name = parsed["name"]
                    if param_name in ("help", "h") or param_name in seen_names:
                        continue
                    seen_names.add(param_name)
                    inputs.append(
                        {
                            "name": param_name,
                            "type": parsed["type"],
                            "required": parsed["required"],
                            "description_en": parsed.get("description_en", ""),
                        }
                    )
    except zipfile.BadZipFile:
        return inputs

    return inputs


def _coerce_scalar_display(display: str) -> Any:
    """Best-effort restore numbers/bools from merged string form (e.g. after stripping `` # ``)."""
    s = display.strip()
    if s == "":
        return display
    try:
        return json.loads(s)
    except (json.JSONDecodeError, TypeError, ValueError):
        pass
    if re.fullmatch(r"-?\d+", s):
        return int(s)
    if re.fullmatch(r"-?\d+\.\d+", s):
        return float(s)
    low = s.lower()
    if low in ("true", "false"):
        return low == "true"
    return display


def _scalar_to_node_and_tip(v: Any) -> Tuple[Any, Optional[str]]:
    """Return (typed value, optional comment text) for YAML emission."""
    if isinstance(v, str):
        display, tip = split_string_inline_comment(v)
        return _coerce_scalar_display(display), tip
    return v, None


def _dict_to_commented_map(d: Dict[str, Any]) -> Any:
    """Build ruamel ``CommentedMap``; only scalar ``value # tip`` strings become YAML block comments above keys."""
    from ruamel.yaml.comments import CommentedMap

    cm = CommentedMap()
    for k, v in d.items():
        if k == "_comment":
            continue
        if isinstance(v, dict):
            inner_clean = {kk: vv for kk, vv in v.items() if kk != "_comment"}
            cm[k] = _dict_to_commented_map(inner_clean)
        elif isinstance(v, list):
            cm[k] = _list_to_commented_seq(v)
        else:
            val, tip = _scalar_to_node_and_tip(v)
            cm[k] = val
            if tip:
                cm.yaml_set_comment_before_after_key(k, before=tip + "\n")
    return cm


def _list_to_commented_seq(items: List[Any]) -> Any:
    from ruamel.yaml.comments import CommentedSeq

    seq = CommentedSeq()
    for item in items:
        if isinstance(item, dict):
            seq.append(_dict_to_commented_map(item))
        elif isinstance(item, list):
            seq.append(_list_to_commented_seq(item))
        else:
            val, _ = _scalar_to_node_and_tip(item)
            seq.append(val)
    return seq


def params_dict_to_roundtrip_yaml_text(params: Dict[str, Any]) -> str:
    """Serialize params to YAML with comments restored (ruamel round-trip). Falls back to PyYAML."""
    try:
        from ruamel.yaml import YAML

        cm = _dict_to_commented_map(params)
        y = YAML(typ="rt")
        y.indent(mapping=2, sequence=4, offset=2)
        buf = StringIO()
        y.dump(cm, buf)
        return buf.getvalue()
    except Exception as exc:
        logger.warning(
            "ruamel round-trip YAML failed (%s); falling back to plain yaml.dump",
            exc,
        )
        import yaml as pyyaml

        clean = strip_params_comments_for_db(params)
        return pyyaml.dump(
            clean,
            allow_unicode=True,
            sort_keys=False,
            default_flow_style=False,
            width=float("inf"),
        )
