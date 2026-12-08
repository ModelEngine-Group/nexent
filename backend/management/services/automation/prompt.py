# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
import logging
from abc import ABC, abstractmethod
from typing import Any, Dict, Optional

from nexent.core.concurrency import run_blocking

from contracts.constants.constants import MESSAGE_ROLE
from contracts.constants.constants import MODEL_CONFIG_MAPPING
from nexent.core.agents.prompt.auxiliary import compose_auxiliary_prompt

logger = logging.getLogger("agent_automation.prompt_generator")


from contracts.automation import AutomationPromptContext, AutomationTaskContent
from infrastructure.automation_prompt_text import (
    PROPOSAL_CONFIRMATION_QUESTIONS as PROPOSAL_CONFIRMATION_QUESTIONS,
    _fallback_title as _fallback_title,
    _normalize_task_content as _normalize_task_content,
    detect_instruction_language as detect_instruction_language,
)


class AutomationPromptStrategy(ABC):
    """Strategy interface for automation prompt generation."""

    @abstractmethod
    async def generate_task_content(self, context: AutomationPromptContext) -> AutomationTaskContent:
        raise NotImplementedError


class TemplateAutomationPromptStrategy(AutomationPromptStrategy):
    """Deterministic and fail-open prompt generation strategy."""

    async def generate_task_content(self, context: AutomationPromptContext) -> AutomationTaskContent:
        instruction = context.instruction.strip()
        return AutomationTaskContent(title=_fallback_title(instruction), instruction=instruction)


class LLMAutomationPromptStrategy(AutomationPromptStrategy):
    """LLM-backed strategy with a deterministic fallback strategy."""

    def __init__(self, model_config: Dict[str, Any], fallback: AutomationPromptStrategy):
        self._model_config = model_config
        self._fallback = fallback

    async def generate_task_content(self, context: AutomationPromptContext) -> AutomationTaskContent:
        fallback = await self._fallback.generate_task_content(context)
        try:
            content = await run_blocking(
                "automation-prompt-generation",
                self._generate_sync,
                context,
                lane="model-tool-io",
                owner="config",
            )
            return _normalize_task_content(content, fallback, context.instruction)
        except Exception as exc:
            logger.warning("Failed to generate automation task content, using direct fallback: %s", exc)
            return fallback

    def _generate_sync(
        self,
        context: AutomationPromptContext,
    ) -> str:
        from nexent.core.models import OpenAIModel
        from nexent.core.utils.observer import MessageObserver
        from management.services.model.names import get_model_name_from_config

        values = {"instruction": context.instruction.strip()}
        prompt = compose_auxiliary_prompt(context.language, "automation_task_content", values)
        llm = OpenAIModel(
            observer=MessageObserver(),
            model_id=get_model_name_from_config(self._model_config) if self._model_config.get("model_name") else "",
            api_base=self._model_config.get("base_url", ""),
            api_key=self._model_config.get("api_key", ""),
            temperature=0.2,
            top_p=0.9,
            model_factory=self._model_config.get("model_factory"),
            ssl_verify=self._model_config.get("ssl_verify", True),
            timeout_seconds=self._model_config.get("timeout_seconds"),
            stream=False,
        )
        response = llm([
            {"role": MESSAGE_ROLE["SYSTEM"], "content": prompt.system},
            {"role": MESSAGE_ROLE["USER"], "content": prompt.user.strip()},
        ])
        return getattr(response, "content", "") or ""


class AutomationPromptStrategyFactory:
    """Factory that selects an LLM strategy when the tenant has a usable model."""

    def create(self, tenant_id: str) -> AutomationPromptStrategy:
        fallback = TemplateAutomationPromptStrategy()
        try:
            from management.services.configuration.tenant.settings import tenant_config_manager

            model_config = tenant_config_manager.get_model_config(
                key=MODEL_CONFIG_MAPPING["llm"],
                tenant_id=tenant_id,
            )
            if model_config:
                return LLMAutomationPromptStrategy(model_config, fallback)
        except Exception as exc:
            logger.warning("Failed to resolve automation prompt model, using template strategy: %s", exc)
        return fallback


class AutomationPromptGenerator:
    """Application service that keeps prompt strategy selection out of callers."""

    def __init__(self, factory: Optional[AutomationPromptStrategyFactory] = None):
        self._factory = factory or AutomationPromptStrategyFactory()

    async def generate_task_content(self, context: AutomationPromptContext) -> AutomationTaskContent:
        return await self._factory.create(context.tenant_id).generate_task_content(context)


automation_prompt_generator = AutomationPromptGenerator()
