# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Translate built-in knowledge tool parameters at the catalog and storage boundaries."""

import json

from nexent.core.utils.tools_common_message import (
    KNOWLEDGE_TOOL_SCOPE_FIELDS,
    knowledge_search_inputs,
    parse_knowledge_indices,
)

_TOOL_NAMES_BY_CLASS = {
    "KnowledgeBaseSearchTool": "knowledge_base_search",
    "DataMateSearchTool": "datamate_search",
    "AidpSearchTool": "aidp_search",
    "IndependentAidpSearchTool": "ind_aidp_search",
    "DifySearchTool": "dify_search",
    "IdataSearchTool": "idata_search",
    "HaotianSearchTool": "haotian_search",
    "RAGFlowSearchTool": "ragflow_search",
}
_JSON_STORAGE = {"dify_search", "idata_search", "ragflow_search"}
_SEARCH_SKILLS = {
    "search-knowledge-base": "knowledge_base_search",
    "search-datamate": "datamate_search",
    "search-dify": "dify_search",
    "search-idata": "idata_search",
}


def knowledge_tool_name(name, class_name=None):
    return _TOOL_NAMES_BY_CLASS.get(class_name, name)


def _read_saved_scope(name, value):
    if name == "haotian_search":
        from nexent.core.tools import HaotianSearchTool

        return [item.strip() for item in HaotianSearchTool._parse_dataset_ids(value)]
    if value is None or (isinstance(value, str) and not value.strip()):
        return []
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except json.JSONDecodeError as exc:
            raise ValueError("index_names must be an array of non-empty strings") from exc
    if isinstance(value, list):
        value = [str(item) if type(item) is int else item for item in value]
    return parse_knowledge_indices(value)


def storage_knowledge_params(name, params):
    if name not in KNOWLEDGE_TOOL_SCOPE_FIELDS or not params or "index_names" not in params:
        return params
    native = KNOWLEDGE_TOOL_SCOPE_FIELDS[name]
    ids = list(dict.fromkeys(parse_knowledge_indices(params["index_names"], legacy=native == "index_names")))
    limit = 10 if native == "kds_list" else 50 if name == "knowledge_base_search" else None
    if limit is not None and len(ids) > limit:
        raise ValueError(f"index_names supports up to {limit} knowledge bases")
    if native != "index_names" and params.get(native) is not None:
        old_ids = _read_saved_scope(name, params[native])
        if ids != list(dict.fromkeys(old_ids)):
            raise ValueError(f"index_names conflicts with {native}")
    return {
        **{key: value for key, value in params.items() if key != "index_names"},
        native: json.dumps(ids, ensure_ascii=False) if name in _JSON_STORAGE else ids,
    }


def project_knowledge_params(name, params):
    if params is None or name not in KNOWLEDGE_TOOL_SCOPE_FIELDS:
        return params
    native = KNOWLEDGE_TOOL_SCOPE_FIELDS[name]
    if native not in params:
        return params
    value = params[native]
    return {
        **{key: value for key, value in params.items() if key != native},
        "index_names": _read_saved_scope(name, value),
    }


def knowledge_skill_tool_name(skill_name):
    name = _SEARCH_SKILLS.get(skill_name or "")
    if name is None and skill_name:
        unaliased, separator, suffix = skill_name.rpartition("_")
        if separator and suffix.isdecimal():
            name = _SEARCH_SKILLS.get(unaliased)
    return name


def skill_knowledge_params(skill_name, params, declared_fields):
    name = knowledge_skill_tool_name(skill_name)
    if name is None:
        return params
    native = KNOWLEDGE_TOOL_SCOPE_FIELDS[name]
    physical = storage_knowledge_params(name, params)
    return project_knowledge_params(name, physical) if "index_names" in declared_fields else physical


def project_knowledge_tool(record, *, canonical):
    name = knowledge_tool_name(record.get("name"), record.get("class_name"))
    if name not in KNOWLEDGE_TOOL_SCOPE_FIELDS or record.get("source") != "local":
        return record
    native = KNOWLEDGE_TOOL_SCOPE_FIELDS[name]
    inputs = knowledge_search_inputs()
    if name == "ragflow_search":
        from nexent.core.tools import RAGFlowSearchTool

        inputs["doc_id"] = RAGFlowSearchTool.inputs["doc_id"]
    if not canonical:
        if name == "idata_search":
            inputs["question"] = inputs.pop("query")
        if name in {"aidp_search", "ind_aidp_search", "ragflow_search"}:
            inputs[native] = inputs.pop("index_names")
            if name == "ragflow_search":
                inputs[native] = {
                    "type": "string",
                    "nullable": True,
                    "description": "Optional JSON array string of selected RAGFlow dataset IDs.",
                    "description_zh": "可选。用于本次检索的知识库 ID 的 JSON 数组字符串。",
                }
        elif name != "knowledge_base_search":
            inputs.pop("index_names")
        return {**record, "inputs": json.dumps(inputs, ensure_ascii=False)}
    params = []
    for spec in record.get("params") or []:
        if name == "ind_aidp_search" and spec["name"] == "kwargs":
            continue
        if spec["name"] != native:
            params.append(spec)
            continue
        value = project_knowledge_params(name, {native: spec.get("default")})["index_names"]
        params.append({
            **spec, "name": "index_names", "type": "array", "default": value,
            "description": "Default knowledge bases", "description_zh": "默认知识库",
        })
    return {**record, "params": params, "inputs": json.dumps(inputs, ensure_ascii=False)}
