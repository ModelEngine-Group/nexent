# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Parse tenant Skill configuration and schema files consistently across services."""

import json
import logging
from typing import Any, Dict, List, Optional

import yaml
from contracts.errors.exceptions import SkillException
from nexent.skills.text_codec import decode_skill_text

logger = logging.getLogger(__name__)


def _params_dict_to_storable(data: Dict[str, Any]) -> Dict[str, Any]:
    """Ensure params are JSON-serializable for the database JSON column."""
    try:
        return json.loads(json.dumps(data, default=str))
    except (TypeError, ValueError) as exc:
        raise SkillException(
            f"params from config/config.yaml cannot be stored: {exc}"
        ) from exc


def _comment_text_from_token(tok: Any) -> Optional[str]:
    """Normalize a ruamel CommentToken (or similar) to tooltip text after ``#``."""
    if tok is None:
        return None
    val = getattr(tok, "value", None)
    if isinstance(val, str):
        s = val.strip()
        if s.startswith("#"):
            return s[1:].strip()
    return None


def _tuple_slot2(tok_container: Any) -> Any:
    """Return ruamel per-key tuple slot index 2 (EOL / before-next-key comment token)."""
    if not tok_container or len(tok_container) <= 2:
        return None
    return tok_container[2]


def _is_before_next_sibling_comment_token(tok: Any) -> bool:
    """True if token is a comment line placed *above the next key* (starts with newline in ruamel)."""
    if tok is None:
        return False
    val = getattr(tok, "value", None)
    return isinstance(val, str) and val.startswith("\n")


def _flatten_ca_comment_to_text(comment_field: Any) -> Optional[str]:
    """Join ``#`` lines from ``ca.comment`` (block header above first key in map or first list item)."""
    if not comment_field:
        return None
    parts: List[str] = []
    if isinstance(comment_field, list):
        for part in comment_field:
            if part is None:
                continue
            if isinstance(part, list):
                for tok in part:
                    t = _comment_text_from_token(tok)
                    if t:
                        parts.append(t)
            else:
                t = _comment_text_from_token(part)
                if t:
                    parts.append(t)
    if not parts:
        return None
    return " ".join(parts)


def _comment_from_map_block_header(cm: Any) -> Optional[str]:
    """Lines above the first key in this ``CommentedMap`` (``ca.comment``)."""
    ca = getattr(cm, "ca", None)
    if not ca or not ca.comment:
        return None
    return _flatten_ca_comment_to_text(ca.comment)


def _tooltip_for_commented_map_key(
    cm: Any, ordered_keys: List[Any], index: int, key: Any
) -> Optional[str]:
    """Collect tooltip text: block header, line-above key, and same-line EOL ``#`` for one mapping key."""
    tips: List[str] = []
    if index == 0:
        h = _comment_from_map_block_header(cm)
        if h:
            tips.append(h)
    if index > 0:
        prev_k = ordered_keys[index - 1]
        ca = getattr(cm, "ca", None)
        if ca and ca.items:
            prev_tup = ca.items.get(prev_k)
            tok = _tuple_slot2(prev_tup) if prev_tup else None
            if _is_before_next_sibling_comment_token(tok):
                t = _comment_text_from_token(tok)
                if t:
                    tips.append(t)
    ca = getattr(cm, "ca", None)
    if ca and ca.items:
        tup = ca.items.get(key)
        tok = _tuple_slot2(tup) if tup else None
        if tok is not None and not _is_before_next_sibling_comment_token(tok):
            t = _comment_text_from_token(tok)
            if t:
                tips.append(t)
    if not tips:
        return None
    return " ".join(tips)


def _tooltip_for_commented_seq_index(seq: Any, index: int) -> Optional[str]:
    """Same rules as maps: ``ca.comment`` for item 0; slot 0 on previous item for 'line above next'."""
    tips: List[str] = []
    if index == 0:
        ca = getattr(seq, "ca", None)
        if ca and ca.comment:
            h = _flatten_ca_comment_to_text(ca.comment)
            if h:
                tips.append(h)
    if index > 0:
        ca = getattr(seq, "ca", None)
        if ca and ca.items:
            prev_tup = ca.items.get(index - 1)
            if prev_tup and len(prev_tup) > 0 and prev_tup[0] is not None:
                tok = prev_tup[0]
                if _is_before_next_sibling_comment_token(tok):
                    t = _comment_text_from_token(tok)
                    if t:
                        tips.append(t)
    ca = getattr(seq, "ca", None)
    if ca and ca.items:
        tup = ca.items.get(index)
        if tup:
            tok = _tuple_slot2(tup)
            if tok is not None and not _is_before_next_sibling_comment_token(tok):
                t = _comment_text_from_token(tok)
                if t:
                    tips.append(t)
    if not tips:
        return None
    return " ".join(tips)


def _apply_inline_comment_to_scalar(val: Any, comment: Optional[str]) -> Any:
    """Append `` # comment`` to scalars so the UI can show tooltips (same as frontend convention)."""
    if not comment:
        return val
    if isinstance(val, str):
        return f"{val} # {comment}"
    if isinstance(val, (dict, list)):
        return val
    try:
        encoded = json.dumps(val, ensure_ascii=False)
    except (TypeError, ValueError):
        encoded = str(val)
    return f"{encoded} # {comment}"


def _commented_tree_to_plain(node: Any) -> Any:
    """Turn ruamel CommentedMap/Seq into plain dict/list.

    YAML ``#`` comments are merged only into **scalar** values as ``value # tip`` (same as the UI).
    Block / line-above-key comments attached to **mapping or list values** are not persisted (no ``_comment`` keys).
    """
    from ruamel.yaml.comments import CommentedMap, CommentedSeq

    if isinstance(node, CommentedMap):
        ordered_keys = list(node.keys())
        out: Dict[str, Any] = {}
        for i, k in enumerate(ordered_keys):
            v = node[k]
            plain_v = _commented_tree_to_plain(v)
            tip = _tooltip_for_commented_map_key(node, ordered_keys, i, k)
            if tip is not None and not isinstance(plain_v, (dict, list)):
                plain_v = _apply_inline_comment_to_scalar(plain_v, tip)
            out[k] = plain_v
        return out
    if isinstance(node, CommentedSeq):
        out_list: List[Any] = []
        for i, v in enumerate(node):
            plain_v = _commented_tree_to_plain(v)
            tip = _tooltip_for_commented_seq_index(node, i)
            if tip is not None and not isinstance(plain_v, (dict, list)):
                plain_v = _apply_inline_comment_to_scalar(plain_v, tip)
            out_list.append(plain_v)
        return out_list
    return node


def _ruamel_tree_to_plain(node: Any) -> Any:
    """Convert ruamel CommentedMap/Seq to plain dict/list with NO comment merging.

    Used for parsing config.yaml into config_values where the value must be clean
    (e.g. ``/mnt/nexent`` not ``/mnt/nexent # Initial workspace path``).
    """
    from ruamel.yaml.comments import CommentedMap, CommentedSeq

    if isinstance(node, CommentedMap):
        return {k: _ruamel_tree_to_plain(v) for k, v in node.items()}
    if isinstance(node, CommentedSeq):
        return [_ruamel_tree_to_plain(v) for v in node]
    return node


def _parse_yaml_ruamel_plain(text: str) -> Dict[str, Any]:
    """Parse YAML with ruamel round-trip and return plain dict (no comment merging).

    Used for ``config.yaml`` → ``config_values`` where scalar values must be clean.
    """
    from ruamel.yaml import YAML
    from ruamel.yaml.comments import CommentedMap

    y = YAML(typ="rt")
    try:
        root = y.load(text)
    except Exception as exc:
        raise SkillException(f"Invalid YAML in config/config.yaml: {exc}") from exc
    if root is None:
        return {}
    if isinstance(root, CommentedMap):
        plain = _ruamel_tree_to_plain(root)
    elif isinstance(root, dict):
        plain = root
    else:
        raise SkillException(
            "config/config.yaml must contain a JSON or YAML object (mapping), not a list or scalar"
        )
    if not isinstance(plain, dict):
        raise SkillException(
            "config/config.yaml must contain a JSON or YAML object (mapping), not a list or scalar"
        )
    return _params_dict_to_storable(plain)


def _parse_yaml_with_ruamel_merge_eol_comments(text: str) -> Dict[str, Any]:
    """Parse YAML with ruamel; merge ``#`` into scalar values only (``value # tip`` for the UI).

    Does not inject ``_comment`` into nested objects; non-scalar-adjacent YAML comments are dropped.
    """
    from ruamel.yaml import YAML
    from ruamel.yaml.comments import CommentedMap

    # Round-trip loader preserves ``CommentedMap`` and comment tokens; ``safe`` returns plain dict.
    y = YAML(typ="rt")
    try:
        root = y.load(text)
    except Exception as exc:
        raise SkillException(f"Invalid YAML in config/config.yaml: {exc}") from exc
    if root is None:
        return {}
    if isinstance(root, CommentedMap):
        plain = _commented_tree_to_plain(root)
    elif isinstance(root, dict):
        plain = root
    else:
        raise SkillException(
            "config/config.yaml must contain a JSON or YAML object (mapping), not a list or scalar"
        )
    if not isinstance(plain, dict):
        raise SkillException(
            "config/config.yaml must contain a JSON or YAML object (mapping), not a list or scalar"
        )
    return _params_dict_to_storable(plain)


def _parse_yaml_fallback_pyyaml(text: str) -> Dict[str, Any]:
    """Parse YAML with PyYAML (comments are dropped)."""
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise SkillException(
            f"Invalid JSON or YAML in config/config.yaml: {exc}"
        ) from exc
    if data is None:
        return {}
    if not isinstance(data, dict):
        raise SkillException(
            "config/config.yaml must contain a JSON or YAML object (mapping), not a list or scalar"
        )
    return _params_dict_to_storable(data)


def _parse_skill_params_from_config_bytes(raw: bytes) -> Dict[str, Any]:
    """Parse JSON or YAML from config/config.yaml bytes (DB upload path; scalar ``#`` tips merged when possible)."""
    text = str(decode_skill_text(raw)).strip()
    if not text:
        return {}
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        try:
            return _parse_yaml_ruamel_plain(text)
        except ImportError:
            logger.warning(
                "ruamel.yaml not installed; YAML comments will be dropped on parse"
            )
            return _parse_yaml_fallback_pyyaml(text)
        except SkillException:
            raise
        except Exception as exc:
            logger.warning(
                "ruamel YAML parse failed (%s); falling back to PyYAML",
                exc,
            )
            return _parse_yaml_fallback_pyyaml(text)
    else:
        if not isinstance(data, dict):
            raise SkillException(
                "config/config.yaml must contain a JSON or YAML object (mapping), not a list or scalar"
            )
        return _params_dict_to_storable(data)


def _parse_skill_schema_from_yaml_bytes(raw: bytes) -> List[Dict[str, Any]]:
    """Parse config/schema.yaml bytes into List[SkillParam].

    Expected YAML structure:
        param_name:
          type: string | number | boolean | array | object
          required: true | false
          description_en: "English description"
          description_zh: "Chinese description"
          depends_on: other_param_name

    Returns a list of param dicts with name, type, required, description_en,
    description_zh, depends_on — matching frontend SkillParam interface.
    """
    text = str(decode_skill_text(raw)).strip()
    if not text:
        logger.warning("[schema] Empty raw bytes for schema.yaml")
        return []
    data: Any = None
    parse_method = "unknown"
    try:
        data = json.loads(text)
        parse_method = "json"
    except json.JSONDecodeError:
        try:
            data = _parse_yaml_with_ruamel_merge_eol_comments(text)
            parse_method = "ruamel"
        except ImportError:
            data = _parse_yaml_fallback_pyyaml(text)
            parse_method = "pyyaml"
        except SkillException:
            raise
        except Exception:
            try:
                data = _parse_yaml_fallback_pyyaml(text)
                parse_method = "pyyaml"
            except Exception as exc:
                logger.warning("[schema] All YAML parsers failed: %s", exc)
                return []

    if not isinstance(data, dict):
        logger.warning(
            "[schema] Parsed data is not a dict (type=%s, parse_method=%s)",
            type(data).__name__,
            parse_method,
        )
        return []

    result: List[Dict[str, Any]] = []
    for param_name, meta in data.items():
        if not isinstance(meta, dict):
            logger.debug(
                "[schema] Skipping param '%s': meta is not a dict (%s)",
                param_name,
                type(meta).__name__,
            )
            continue
        result.append(
            {
                "name": param_name,
                "type": meta.get("type", "string"),
                "required": bool(meta.get("required", False)),
                "description_en": meta.get(
                    "description_en", meta.get("description", "")
                ),
                "description_zh": meta.get("description_zh", ""),
                "depends_on": meta.get("depends_on"),
            }
        )
    return result
