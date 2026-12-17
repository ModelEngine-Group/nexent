# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Authorized Agent context, time context and monitoring preparation."""

from contracts.agent import AgentRunContext
from contracts.constants.environment import APP_VERSION, OPS_MONITORING_ENABLED
from infrastructure.agent_context_inputs import (
    build_context_inputs as build_context_inputs,
    prepend_current_time as prepend_current_time,
    strip_current_time_prefix as strip_current_time_prefix,
)
from nexent.monitor import AgentRunMetadata


def build_authorized_context_input(agent_run_info, historical_context=None):
    from nexent.core.agents.context.authorized_input import build_authorized_context_input as build_context

    return build_context(agent_run_info, historical_context)


def trajectory_source_message_id(request, user_id, tenant_id):
    """Accept only the identity-bound receipt produced by server-side message saving."""
    receipt = request.__dict__.get("_trajectory_message_receipt")
    if getattr(request, "is_debug", False) or not isinstance(receipt, dict):
        return None
    if (receipt.get("tenant_id"), receipt.get("user_id"), receipt.get("conversation_id")) != (
        tenant_id, user_id, str(request.conversation_id),
    ):
        return None
    value = receipt.get("message_id")
    if (
        type(value) is str and value.isascii() and value.isdecimal()
        and 0 < len(value) <= 10 and value[0] != "0" and int(value) <= 2147483647
    ):
        return value
    return None


def build_agent_run_context(
    request, user_id: str, tenant_id: str, language: str, *, extra_metadata: dict,
    user_query: str | None = None,
):
    """Bind shared monitoring metadata before the compiler resolves memory policy."""
    from infrastructure.trace.bootstrap import monitoring_manager
    from management.services.monitoring.identity import resolve_monitoring_user_email
    from nexent.monitor.local_content import local_capture_enabled

    monitoring_groups = None
    if OPS_MONITORING_ENABLED and not request.is_debug:
        from management.db.identity.group import query_group_ids_by_user_in_tenant

        try:
            monitoring_groups = tuple(query_group_ids_by_user_in_tenant(user_id, tenant_id))
        except Exception:
            monitoring_groups = None

    extra_metadata = {**extra_metadata}
    extra_metadata.pop("trajectory_source_message_id", None)
    if local_capture_enabled(monitoring_manager):
        extra_metadata["app_version"] = APP_VERSION
        source = trajectory_source_message_id(request, user_id, tenant_id)
        if source is not None:
            extra_metadata["trajectory_source_message_id"] = source
    metadata = monitoring_manager.bind_agent_context(
        AgentRunMetadata(
            agent_id=request.agent_id,
            conversation_id=request.conversation_id,
            user_id=user_id,
            monitoring_group_ids=monitoring_groups,
            user_email=resolve_monitoring_user_email(user_id, tenant_id),
            tenant_id=tenant_id,
            query=user_query if user_query is not None else request.query,
            is_debug=request.is_debug,
            language=language,
            memory_enabled=False if request.is_debug else None,
            history_count=len(request.history) if request.history else 0,
            minio_files_count=len(request.minio_files) if request.minio_files else 0,
            extra_metadata=extra_metadata,
        )
    )
    return AgentRunContext(metadata, not request.is_debug)
