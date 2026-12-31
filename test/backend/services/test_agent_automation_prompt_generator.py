# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
from types import SimpleNamespace

import pytest

from tools.automation.prompt_text import _extract_json, _normalize_model_output, _normalize_task_content
from management.services.automation import prompt as prompt_generator
from management.services.automation.prompt import (
    AutomationPromptStrategy,
    AutomationPromptStrategyFactory,
    AutomationPromptContext,
    AutomationPromptGenerator,
    AutomationTaskContent,
    LLMAutomationPromptStrategy,
    TemplateAutomationPromptStrategy,
)
from tools.automation.prompt_text import detect_instruction_language, schedule_error_message


@pytest.mark.parametrize(("details", "confirming", "chinese", "english"), [
    ({"reason": "EXECUTION_TIME_PASSED"}, False, "未来的时间", "future time"),
    ({"reason": "EXECUTION_TIME_PASSED"}, True, "任务尚未创建", "No task was created"),
    ({"reason": "INVALID_CRON_EXPRESSION"}, True, "重复规则无效", "recurrence rule is invalid"),
    ({"reason": "INTERVAL_TOO_SHORT", "min_interval_seconds": 60}, False, "60 秒", "60 seconds"),
    ({"reason": "NO_FUTURE_FIRE_TIME"}, True, "没有下一次执行时间", "No future run"),
    ({"reason": "INTERVAL_TOO_SHORT", "min_interval_seconds": 0}, True, "草稿", "draft"),
    ({"reason": "SCHEDULE_PARSE_FAILED"}, False, "补充具体时间", "Specify a time"),
    ({"reason": "unknown"}, True, "草稿", "draft"),
])
def test_schedule_errors_give_safe_localized_next_steps(details, confirming, chinese, english):
    for zh, expected in ((True, chinese), (False, english)):
        message = schedule_error_message({**details, "input": "private input"}, zh, confirming=confirming)
        assert expected in message
        assert "private input" not in message


@pytest.mark.asyncio
async def test_template_strategy_keeps_instruction_direct():
    strategy = TemplateAutomationPromptStrategy()

    result = await strategy.generate_task_content(AutomationPromptContext(
        tenant_id="tenant",
        instruction="发一个周报",
    ))

    assert result.instruction == "发一个周报"
    assert result.title == "发送周报"


@pytest.mark.asyncio
async def test_template_strategy_generates_concise_reminder_title():
    content = await TemplateAutomationPromptStrategy().generate_task_content(
        AutomationPromptContext(
            tenant_id="tenant",
            instruction="提醒我提交周报",
        )
    )

    assert content == AutomationTaskContent(
        title="提交周报提醒",
        instruction="提醒我提交周报",
    )


def test_structured_task_content_rejects_reintroduced_schedule_noise():
    fallback = AutomationTaskContent(title="发送你好", instruction="发送一次“你好”")
    content = _normalize_task_content(
        '{"title":"每日问候","instruction":"每天9点发送一次你好"}',
        fallback,
        source="发送一次你好",
    )

    assert content == fallback


def test_structured_task_content_rejects_extra_json_fields():
    fallback = AutomationTaskContent(title="发送你好", instruction="发送一次“你好”")
    content = _normalize_task_content(
        '{"title":"发送你好","instruction":"发送一次你好","cron":"0 9 * * *"}',
        fallback,
        source="发送一次你好",
    )

    assert content == fallback


def test_structured_task_content_rejects_language_translation():
    fallback = AutomationTaskContent(title="发送你好", instruction="发送一次你好")
    content = _normalize_task_content(
        '{"title":"Send hello","instruction":"Send hello once"}',
        fallback,
        source="发送一次你好",
    )

    assert content == fallback


def test_overlong_model_output_falls_back_without_truncating_the_task():
    result = _normalize_model_output(
        "生成周报" * 100,
        "生成周报",
        300,
        source="生成周报",
    )

    assert result == "生成周报"


@pytest.mark.asyncio
async def test_generator_delegates_to_factory_for_creation_time_content():
    calls = []

    class _Strategy(TemplateAutomationPromptStrategy):
        async def generate_task_content(self, context):
            calls.append(context.instruction)
            return AutomationTaskContent(title="整理周报", instruction=f"optimized:{context.instruction}")

    class _Factory:
        def create(self, tenant_id):
            return _Strategy()

    generator = AutomationPromptGenerator(factory=_Factory())
    context = AutomationPromptContext(
        tenant_id="tenant",
        instruction="整理周报",
    )

    first = await generator.generate_task_content(context)
    second = await generator.generate_task_content(context)

    assert first == second == AutomationTaskContent(title="整理周报", instruction="optimized:整理周报")
    assert len(calls) == 2


def test_model_and_json_normalizers_cover_empty_fenced_and_embedded_content():
    assert _normalize_model_output("", "fallback", 10) == "fallback"
    assert _extract_json('```json\n{"title":"A","instruction":"B"}\n```') == {
        "title": "A",
        "instruction": "B",
    }
    assert _extract_json('prefix {"title":"A","instruction":"B"} suffix')["title"] == "A"
    with pytest.raises(ValueError, match="JSON object"):
        _extract_json('["not", "an", "object"]')
    with pytest.raises(ValueError):
        _extract_json("not json")


def test_structured_task_content_rejects_invalid_or_translated_title():
    fallback = AutomationTaskContent(title="发送你好", instruction="发送一次你好")
    assert _normalize_task_content(
        '{"title":"定时任务","instruction":"发送一次你好"}',
        fallback,
        source="发送一次你好",
    ) == fallback
    assert _normalize_task_content(
        '{"title":"Hello","instruction":"发送一次你好"}',
        fallback,
        source="发送一次你好",
    ) == fallback


@pytest.mark.asyncio
async def test_abstract_and_llm_strategies_cover_success_and_fail_open(monkeypatch):
    context = AutomationPromptContext(tenant_id="tenant", instruction="发送一次你好")
    with pytest.raises(NotImplementedError):
        await AutomationPromptStrategy.generate_task_content(object(), context)

    fallback = TemplateAutomationPromptStrategy()
    strategy = LLMAutomationPromptStrategy({"model_name": "model"}, fallback)
    monkeypatch.setattr(
        strategy,
        "_generate_sync",
        lambda *args: '{"title":"发送你好","instruction":"发送一次你好"}',
    )
    assert await strategy.generate_task_content(context) == AutomationTaskContent(
        title="发送你好",
        instruction="发送一次你好",
    )

    monkeypatch.setattr(
        strategy,
        "_generate_sync",
        lambda *args: (_ for _ in ()).throw(RuntimeError("model unavailable")),
    )
    assert await strategy.generate_task_content(context) == AutomationTaskContent(
        title="发送你好",
        instruction="发送一次你好",
    )


def test_llm_strategy_builds_model_request_from_tenant_configuration(monkeypatch):
    captured = {}

    class FakeModel:
        def __init__(self, **kwargs):
            captured["config"] = kwargs

        def __call__(self, messages):
            captured["messages"] = messages
            return SimpleNamespace(content='{"title":"A","instruction":"B"}')

    monkeypatch.setattr("nexent.core.models.OpenAIModel", FakeModel)
    monkeypatch.setattr("contracts.model.names.get_model_name_from_config", lambda config: "resolved-model")
    monkeypatch.setattr(
        prompt_generator,
        "compose_auxiliary_prompt",
        lambda language, operation, values: SimpleNamespace(
            system="system", user=f"Instruction: {values['instruction']}"
        ),
    )
    strategy = LLMAutomationPromptStrategy(
        {
            "model_name": "configured",
            "base_url": "https://example.com",
            "api_key": "secret",
            "model_factory": "openai",
            "ssl_verify": False,
            "timeout_seconds": 10,
        },
        TemplateAutomationPromptStrategy(),
    )

    result = strategy._generate_sync(
        AutomationPromptContext(tenant_id="tenant", instruction="  do work  ", language="en"),
    )

    assert result == '{"title":"A","instruction":"B"}'
    assert captured["config"]["model_id"] == "resolved-model"
    assert captured["config"]["ssl_verify"] is False
    from nexent.core.utils.observer import MessageObserver

    assert isinstance(captured["config"]["observer"], MessageObserver)
    assert captured["messages"][1]["content"] == "Instruction: do work"


def test_prompt_strategy_factory_selects_llm_and_falls_back_on_config_error(monkeypatch):
    factory = AutomationPromptStrategyFactory()
    monkeypatch.setattr(
        "management.services.configuration.tenant.settings.tenant_config_manager.get_model_config",
        lambda **kwargs: {"model_name": "configured"},
    )
    assert isinstance(factory.create("tenant"), LLMAutomationPromptStrategy)

    monkeypatch.setattr(
        "management.services.configuration.tenant.settings.tenant_config_manager.get_model_config",
        lambda **kwargs: (_ for _ in ()).throw(RuntimeError("config unavailable")),
    )
    assert isinstance(factory.create("tenant"), TemplateAutomationPromptStrategy)
