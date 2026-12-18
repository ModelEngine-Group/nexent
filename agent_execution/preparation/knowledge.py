# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Prepare the authorized knowledge search descriptor for AgentOS evaluation."""

import logging

from agentos.protocol import FileToolDescription, KnowledgeSearchBinding, KnowledgeSearchIndexBinding, RevisionedModelBinding
from contracts.constants import environment
from contracts.errors.exceptions import ValidationError
from agent_execution.preparation.model_config import model_record_revision
from infrastructure.knowledge_search import knowledge_search_revision
from infrastructure.rdb.knowledge_search_records import read_knowledge_search_actor, read_knowledge_search_records
from infrastructure.rdb.model_bindings import find_named_rerank_record, get_bound_model
from infrastructure.rdb.execution_models import get_model_by_model_id
from permission.authorization.dac import resolve_knowledge_permissions

logger = logging.getLogger(__name__)
_SEARCH_PARAMS = {"index_names", "top_k", "search_mode", "rerank", "rerank_model_name", "document_paths"}


def _model_binding(record):
    if not record:
        return None
    return RevisionedModelBinding(model_id=record["model_id"], revision=model_record_revision(record))


def _rerank_bindings(tenant_id, model_name):
    try:
        selected = find_named_rerank_record(tenant_id, model_name)
    except Exception:
        logger.warning("Unable to resolve named rerank model for evaluation", exc_info=True)
        selected = None
    default = get_bound_model(tenant_id, "rerank")
    if default and default.get("model_type") != "rerank":
        default = None
    return _model_binding(selected), _model_binding(default)


def resolve_knowledge_base_permissions(records, user_id, tenant_id):
    if not records:
        return {}
    membership, groups = read_knowledge_search_actor(user_id, tenant_id)
    if membership and membership.get("tenant_id") not in {None, "", tenant_id}:
        return {}
    return resolve_knowledge_permissions(
        records, user_id, tenant_id, membership, groups, speed_mode=environment.IS_SPEED_MODE,
    )


def prepare_knowledge_search(tool, user_id: str, tenant_id: str, document_paths) -> bool:
    """Resolve a serializable descriptor without initializing a model or vector client."""
    if tool.class_name != "KnowledgeBaseSearchTool" or tool.source != "local":
        return False
    params = tool.params or {}
    if set(params) - _SEARCH_PARAMS:
        return False
    try:
        binding = KnowledgeSearchBinding(
            description=FileToolDescription(**{
                name: getattr(tool, name) for name in FileToolDescription.model_fields
            }),
            index_names=params.get("index_names") or [],
            allowed=[],
            display_name_to_index={},
            native_documents=True,
            usage=tool.usage,
            # Match the SDK constructor before the strict wire contract sees the value.
            top_k=max(1, min(int(params.get("top_k") or 3), 100)),
            **{name: params[name] for name in ("search_mode", "rerank", "rerank_model_name") if name in params},
        )
    except (ValueError, TypeError, OverflowError):
        return False

    rows = read_knowledge_search_records(tenant_id, binding.index_names)
    by_index = {row["index_name"]: row for row in rows}
    if len(rows) != len(by_index):
        return False
    decisions = resolve_knowledge_base_permissions(rows, user_id, tenant_id)
    allowed = [name for name in dict.fromkeys(binding.index_names) if decisions.get(name) is not None]
    names = {
        name: (by_index[name]["knowledge_name"] or name)
        if name in by_index and by_index[name]["tenant_id"] == tenant_id else name
        for name in binding.index_names
    }
    binding.allowed = [
        KnowledgeSearchIndexBinding(
            knowledge_id=by_index[name]["knowledge_id"], index_name=name,
            revision=knowledge_search_revision(by_index[name]),
        ) for name in allowed
    ]
    binding.display_name_to_index = {display: name for name, display in names.items()}
    if document_paths:
        from time import monotonic
        from uuid import uuid4

        from nexent.storage.models import OperationContext
        from infrastructure.knowledge_tool_files import prepare_authorized_tool_files

        context = OperationContext("runtime-knowledge-tool-" + uuid4().hex, monotonic() + 10)
        binding.file_refs = prepare_authorized_tool_files(
            user_id, tenant_id, [ref.knowledge_id for ref in binding.allowed], document_paths, context=context,
        )
    for name in allowed:
        model_id = by_index[name].get("embedding_model_id")
        model = get_model_by_model_id(model_id, tenant_id) if model_id else None
        if not model or model.get("tenant_id") != tenant_id or model.get("model_type") not in {"embedding", "multi_embedding"}:
            raise ValidationError(f"No embedding model found for index '{name}'.")
        binding.embedding_models[name] = _model_binding(model)
    if allowed and binding.rerank and binding.rerank_model_name:
        binding.reranker, binding.default_reranker = _rerank_bindings(tenant_id, binding.rerank_model_name)

    tool.params = {**params, "index_names": binding.index_names}
    tool.metadata = {
        "prepared_knowledge_search": binding.model_dump(mode="json"),
        "allowed_index_names": allowed,
        "index_name_to_display_map": names,
    }
    return True
