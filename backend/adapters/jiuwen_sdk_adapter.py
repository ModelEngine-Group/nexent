# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""
openjiuwen SDK adapter for Nexent.

The evaluation service handles an unavailable SDK at the import boundary.
"""
import asyncio
import logging
from typing import Tuple

logger = logging.getLogger("jiuwen_adapter")

from contracts.errors.capabilities import JiuwenSDKError


def run_async(coro):
    """
    Safely run async coroutine from sync context (FastAPI or Celery).
    Handles existing event loops properly.
    """
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)

    if loop.is_running():
        try:
            import nest_asyncio
            nest_asyncio.apply()
            return loop.run_until_complete(coro)
        except ImportError:
            def run_in_thread():
                new_loop = asyncio.new_event_loop()
                asyncio.set_event_loop(new_loop)
                try:
                    return new_loop.run_until_complete(coro)
                finally:
                    new_loop.close()

            from nexent.core.agents.orchestration.entry import _get_default_agent_thread_manager
            from nexent.core.concurrency import ManagedTaskSpec, get_current_thread_manager

            manager = get_current_thread_manager() or _get_default_agent_thread_manager()
            return manager.run_sync(
                "model-tool-io",
                ManagedTaskSpec(
                    task_name="jiuwen-coroutine",
                    owner="runtime",
                ),
                run_in_thread,
            )

    return loop.run_until_complete(coro)


# ----------------------------------------------------------------------
# Jiuwen SDK lazy import helpers
# ----------------------------------------------------------------------
def _lazy_import_jiuwen():
    """延迟导入 Jiuwen SDK，避免 openjiuwen 未装时模块级 ImportError"""
    try:
        import openjiuwen  # noqa: F401
    except ImportError as e:
        raise JiuwenSDKError(f"Jiuwen SDK 未安装: {e}") from e

    from openjiuwen.core.foundation.llm.schema.config import (
        ModelRequestConfig,
        ModelClientConfig,
        ProviderType,
    )
    from openjiuwen.dev_tools.prompt_builder.builder.feedback_prompt_builder import (
        FeedbackPromptBuilder,
    )
    from openjiuwen.dev_tools.prompt_builder.builder.badcase_prompt_builder import (
        BadCasePromptBuilder,
    )
    from openjiuwen.dev_tools.tune.base import Case, EvaluatedCase

    # Evaluator metrics (avoid importing openjiuwen.dev_tools.tune package root)
    from openjiuwen.agent_evolving.evaluator.metrics.llm_as_judge import LLMAsJudgeMetric

    return (
        ModelRequestConfig,
        ModelClientConfig,
        ProviderType,
        FeedbackPromptBuilder,
        BadCasePromptBuilder,
        Case,
        EvaluatedCase,
        LLMAsJudgeMetric,
    )


def build_jiuwen_model_configs(model_id: int, tenant_id: str):
    """将 nexent 模型配置转换为 Jiuwen 配置对象"""
    from management.db.model.repository import get_model_by_model_id
    from management.services.model.names import get_model_name_from_config

    ModelRequestConfig, ModelClientConfig, ProviderType, _, _, _, _, _ = _lazy_import_jiuwen()

    model_config = get_model_by_model_id(model_id, tenant_id)
    if not model_config:
        raise JiuwenSDKError(f"model_id={model_id} not found")

    api_base = (model_config.get("base_url", "") or "").strip()
    if not api_base:
        api_base = "https://api.openai.com/v1"

    # Jiuwen ModelClientConfig defaults to timeout=60.0, max_retries=3.
    # For prompt optimization calls, 60s can be too small. Reuse Nexent model config timeout_seconds.
    timeout_seconds = model_config.get("timeout_seconds")
    if timeout_seconds is None:
        timeout_seconds = 120

    ssl_cert = model_config.get("ssl_cert") or None
    ssl_verify = model_config.get("ssl_verify", True)
    if ssl_verify and not ssl_cert:
        ssl_verify = False

    client_config = ModelClientConfig(
        client_provider=ProviderType.OpenAI,
        api_key=model_config["api_key"],
        api_base=api_base,
        timeout=float(timeout_seconds),
        verify_ssl=ssl_verify,
        ssl_cert=ssl_cert,
    )

    request_config = ModelRequestConfig(
        model_name=get_model_name_from_config(model_config),
        temperature=0.3,
    )
    return request_config, client_config


# ----------------------------------------------------------------------
# Main adapter class
# ----------------------------------------------------------------------
class JiuwenSDKAdapter:
    """
    Jiuwen SDK 调用适配器

    封装 Jiuwen SDK 的所有调用，内部不处理降级，
    Raises JiuwenSDKError when optimization fails.
    """

    def __init__(self, model_id: int, tenant_id: str):
        self.model_id = model_id
        self.tenant_id = tenant_id
        self.logger = logging.getLogger("jiuwen_adapter")

    def _ensure_available(self):
        """确保 Jiuwen SDK 可用"""
        try:
            import openjiuwen  # noqa: F401
        except ImportError as e:
            raise JiuwenSDKError(f"Jiuwen SDK 未安装: {e}") from e

    def evaluate_semantic_consistency(
        self,
        *,
        question: str,
        expected_answer: str,
        model_answer: str,
        user_metrics: str = "",
        judge_invoker=None,
    ) -> Tuple[float, str]:
        """LLM-as-judge semantic consistency scoring.

        Returns:
            (score, reason)

        Notes:
            openjiuwen 0.1.13 implements LLMAsJudgeMetric as a binary metric
            (1.0 pass / 0.0 fail) by parsing a JSON result from the judge model.
            ``metric.compute()`` only returns the numeric score; the actual judge
            verdict (with ``result`` and ``reason``) lives in the LLM response.
            We invoke the model directly here so we can extract **both** the score
            and the human-readable reason from the same response.
        """
        self._ensure_available()

        if judge_invoker is None:
            try:
                from openjiuwen.agent_evolving.evaluator.metrics.llm_as_judge import (
                    LLMAsJudgeMetric,
                )
            except Exception as exc:
                raise JiuwenSDKError(f"Failed to import LLMAsJudgeMetric: {exc}") from exc

            request_config, client_config = build_jiuwen_model_configs(self.model_id, self.tenant_id)

            metric = LLMAsJudgeMetric(
                model_config=request_config,
                model_client_config=client_config,
                user_metrics=user_metrics or "",
            )

            template = metric._template
        else:
            from openjiuwen.agent_evolving.evaluator.templates import LLM_METRIC_TEMPLATE

            template = LLM_METRIC_TEMPLATE.format({"user_metrics": user_metrics or ""})

        # Build the same prompt that ``metric.compute()`` uses.
        messages = template.format({
            "question": str(question or ""),
            "expected_answer": str(expected_answer),
            "model_answer": str(model_answer),
        }).to_messages()

        # Append a directive requiring Chinese output for the evaluation reason.
        # This ensures consistent Chinese language in the report regardless of
        # the judge model's default language.
        chinese_directive = (
            "\n\nIMPORTANT: You MUST respond in Chinese for the 'reason' field. "
            "The reason must be a clear explanation in Simplified Chinese. "
            "重要提示：'reason' 字段必须使用中文撰写，用简洁的中文解释评判结果。"
        )

        if messages:
            last = messages[-1]
            last_role = getattr(last, "role", None)
            # Default template returns a single UserMessage with role="user"
            if last_role == "user":
                last.content = (last.content or "") + chinese_directive
            else:
                # Append a new user message with the directive
                from openjiuwen.core.foundation.llm import UserMessage
                messages.append(UserMessage(content=chinese_directive.lstrip("\n")))

        try:
            if judge_invoker is None:
                response = asyncio.run(metric._model.invoke(messages)).content
            else:
                response = judge_invoker(messages)
        except Exception as exc:
            raise JiuwenSDKError(f"Judge LLM invoke failed: {exc}") from exc

        try:
            from openjiuwen.agent_evolving.utils import TuneUtils
            data = TuneUtils.parse_json_from_llm_response(response)
        except Exception as exc:
            raise JiuwenSDKError(f"Failed to parse judge response: {exc}") from exc

        if not isinstance(data, dict):
            raise JiuwenSDKError(f"Judge response is not a JSON object: {response!r}")

        result = data.get("result")
        if result is True or (isinstance(result, str) and result.strip().lower() == "true"):
            score = 1.0
        else:
            score = 0.0

        raw_reason = data.get("reason")
        if isinstance(raw_reason, str):
            reason = raw_reason.strip()
        elif isinstance(raw_reason, dict):
            reason = raw_reason.get("reason") or ""
        else:
            reason = ""
        if not reason:
            reason = "通过" if score >= 1.0 else "失败"

        return score, reason

