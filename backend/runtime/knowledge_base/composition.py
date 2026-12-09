# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Bind Runtime job policy to a fresh signed Management resource grant."""

from contextlib import contextmanager

from contracts.agentos_knowledge import KnowledgeFileDelete, KnowledgeFileUpload
from nexent.storage.errors import ScopeDenied
from runtime.knowledge_base.jobs import KnowledgeJobs

from infrastructure.knowledge_runtime import knowledge_runtime_ports


def require_knowledge_grant(reference, grant, *, action):
    if grant.action != action or any(
        getattr(reference, name) != getattr(grant, name) for name in ("knowledge_id", "file_id", "file_version")
    ):
        raise ScopeDenied()
    if isinstance(reference, KnowledgeFileUpload) and (
        grant.source is None or grant.artifact != reference.artifact
        or grant.parser_version != reference.parser_version or grant.embedding_model_id != reference.embedding_model.model_id
    ):
        raise ScopeDenied()


@contextmanager
def knowledge_jobs(actor, grant, *, context):
    def authorized(reference, *, context):
        context.remaining()
        require_knowledge_grant(reference, grant, action=grant.action)
        if isinstance(reference, KnowledgeFileUpload) and (
            grant.action not in {"upload", "execute"}
            or grant.source is None
            or reference.artifact != grant.artifact
            or reference.parser_version != grant.parser_version
        ):
            raise ScopeDenied()
        if isinstance(reference, KnowledgeFileDelete) and grant.action != "delete":
            raise ScopeDenied()

    with knowledge_runtime_ports(actor, context=context) as records:
        yield KnowledgeJobs(records, authorize=authorized)


def management_knowledge_client():
    """Use the signed AgentOS transport for Management-owned resources."""
    import httpx

    from contracts.constants import environment

    from infrastructure.agentos_client import AgentOSClient

    return AgentOSClient(
        environment.MANAGEMENT_AGENTOS_URL,
        lambda **kwargs: httpx.AsyncClient(trust_env=False, **kwargs),
    )


def default_service():
    from runtime.knowledge_base.service import KnowledgeService
    from runtime.model.service import ModelService

    from infrastructure.model_adapter import get_adapter_from_config
    from infrastructure.rdb.model_invocation import read_invocation_model

    return KnowledgeService(
        management_knowledge_client(),
        ModelService(read_invocation_model, get_adapter_from_config),
    )
