# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Bind shared automation intent analysis to Management's model client."""

import logging
from typing import Any, Dict, Optional

from contracts.automation import AutomationIntentContext as AutomationIntentContext
from contracts.constants.constants import MODEL_CONFIG_MAPPING
from infrastructure.automation_intent import (
    AutomationIntentAnalysisStrategy as AutomationIntentAnalysisStrategy,
    LLMAutomationIntentStrategy as SharedLLMStrategy,
    RuleBasedAutomationIntentStrategy as RuleBasedAutomationIntentStrategy,
)
from management.services.model.runtime_api import invoke_chat_prompt
from infrastructure.rdb.model_records import get_model_by_model_id

logger = logging.getLogger("agent_automation.intent_analyzer")


class LLMAutomationIntentStrategy(SharedLLMStrategy):
    def __init__(self, model_id: int, fallback: AutomationIntentAnalysisStrategy):
        super().__init__(model_id, fallback, invoke_chat_prompt=invoke_chat_prompt)


def resolve_automation_model_id(model_id: int | None, tenant_id: str) -> int | None:
    if model_id is not None:
        selected = get_model_by_model_id(model_id, tenant_id)
        if selected and selected.get("model_type") == "llm":
            return model_id

    from management.services.configuration.tenant.settings import tenant_config_manager

    model_config = tenant_config_manager.get_model_config(key=MODEL_CONFIG_MAPPING["llm"], tenant_id=tenant_id)
    return (model_config or {}).get("model_id")


class AutomationIntentStrategyFactory:
    def create(self, context: AutomationIntentContext) -> AutomationIntentAnalysisStrategy:
        fallback = RuleBasedAutomationIntentStrategy()
        try:
            model_id = resolve_automation_model_id(context.model_id, context.tenant_id)
            if model_id:
                return LLMAutomationIntentStrategy(model_id, fallback)
        except Exception as exc:
            logger.warning("Failed to resolve automation intent model, using rule fallback: %s", exc)
        return fallback


class AutomationIntentAnalyzer:
    def __init__(self, factory: Optional[AutomationIntentStrategyFactory] = None):
        self._factory = factory or AutomationIntentStrategyFactory()

    async def analyze(self, context: AutomationIntentContext) -> Dict[str, Any]:
        return await self._factory.create(context).analyze(context)


automation_intent_analyzer = AutomationIntentAnalyzer()
