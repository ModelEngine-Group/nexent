# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Tenant-scoped chat invocations within Runtime."""

from agentos.protocol import ChatInvocation, ChatMessage, ChatOptions
from infrastructure.agentos_identity import ServicePrincipal
from infrastructure.model_adapter import get_adapter_from_config
from infrastructure.rdb.model_invocation import read_invocation_model
from runtime.model.inference import ModelService


async def invoke_chat_prompt(
    *, model_id: int, system_prompt: str, user_prompt: str, user_id: str, tenant_id: str,
    options: ChatOptions | None = None, model_service: ModelService | None = None,
) -> str:
    if model_service is None:
        model_service = ModelService(read_invocation_model, get_adapter_from_config)
    payload = ChatInvocation(
        model_id=model_id, input=[ChatMessage(role="system", content=system_prompt),
                                  ChatMessage(role="user", content=user_prompt)], options=options,
    )
    result = await model_service.invoke(payload, ServicePrincipal(user_id, tenant_id))
    content = result.output.get("content") if isinstance(result.output, dict) else None
    return content if isinstance(content, str) else ""
