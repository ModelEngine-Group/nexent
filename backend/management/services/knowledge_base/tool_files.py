# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Resolve document selection to current authorized knowledge file identities."""

from management.services.knowledge_base.file.authorization import KnowledgeFileAuthorization

from infrastructure.storage.knowledge.cleanse import knowledge_resource_ports
from permission.authorization.knowledge_tool_files import resolve_authorized_tool_files


def resolve_tool_files(records, user_id, knowledge_ids, paths, *, context):
    if paths and knowledge_ids:
        KnowledgeFileAuthorization(records, user_id=user_id).resolve_knowledges(knowledge_ids, edit=False, context=context)
    return resolve_authorized_tool_files(records, knowledge_ids, paths, context=context)


def prepare_tool_files(user_id, tenant_id, knowledge_ids, paths, *, context):
    if not paths:
        return None
    with knowledge_resource_ports(tenant_id, user_id, context=context, include_files=True) as records:
        return resolve_tool_files(records, user_id, knowledge_ids, paths, context=context)
