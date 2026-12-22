# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Normalize automation prompt output and select its display language."""

import json
import logging
import re
from typing import Any, Dict

from contracts.agent.automation import AutomationTaskContent
from contracts.constants.constants import LANGUAGE

logger = logging.getLogger("agent_automation.prompt_generator")


_ORCHESTRATION_TERMS = (
    "定时任务",
    "自动任务",
    "计划时间",
    "触发类型",
    "时区",
    "已绑定",
    "工具能力",
    "配置文件",
    "重试",
    "失败",
    "错误",
    "异常",
    "日志",
    "当前会话",
    "会话上下文",
    "不要编造",
    "scheduled task",
    "automation task",
    "scheduled time",
    "trigger type",
    "timezone",
    "bound capabilities",
    "configuration file",
    "retry",
    "if it fails",
    "on failure",
    "error handling",
    "error log",
    "current conversation",
    "conversation context",
    "do not fabricate",
    "agent",
    "tool",
    "utc",
)
_SCHEDULE_NOISE_PATTERNS = (
    re.compile(r"(?:每天|每日|每晚|每周|每星期|每月|每年|每季度|工作日|周末)"),
    re.compile(r"每(?:隔\s*)?(?:\d+|[一二两三四五六七八九十百半]+)?\s*(?:秒|分钟|小时|天|周)"),
    re.compile(r"(?:上午|早上|中午|下午|晚上|凌晨|午夜)?\s*\d{1,2}\s*(?:[:：点时])"),
    re.compile(r"\b(?:every|daily|weekly|monthly|yearly)\b", re.IGNORECASE),
)


def detect_instruction_language(instruction: str) -> str:
    """Select the prompt language from the extracted business action."""
    return LANGUAGE["ZH"] if re.search(r"[\u3400-\u9fff]", instruction) else LANGUAGE["EN"]


def render_automation_execution_query(instruction: str) -> str:
    """Frame a saved instruction for this execution of an existing task."""
    if detect_instruction_language(instruction) == LANGUAGE["ZH"]:
        guidance = (
            "当前正在执行一个已创建的定时任务。请立即完成下方指令要求的动作。"
            "不要创建、修改或重新安排定时任务，也不要调用任务创建工具。"
            "如果指令要求提醒用户，请直接给出本次提醒内容。历史对话仅供参考。"
        )
        return f"{guidance}\n\n任务指令：\n{instruction}"
    guidance = (
        "This task is already scheduled and is now executing. Perform the action in the instruction below now. "
        "Do not create, update, or reschedule a task or call a task creation tool. "
        "If the instruction asks for a reminder, deliver the reminder now. Use earlier conversation only as context."
    )
    return f"{guidance}\n\nTask instruction:\n{instruction}"


PROPOSAL_CONFIRMATION_QUESTIONS = {
    "zh": "定时任务草稿已生成。请核对任务和执行时间。要创建这个定时任务吗？可以回复「好」「可以」，或点击「创建任务」。",
    "en": "The scheduled-task draft is ready. Review the task and schedule. Create this task? Reply “yes” or use the Create task button.",
}


def _normalize_model_output(content: str, fallback: str, max_length: int, source: str = "") -> str:
    normalized = re.sub(r"<think>[\s\S]*?</think>", "", content or "", flags=re.IGNORECASE).strip()
    normalized = normalized.removeprefix("```text").removeprefix("```markdown").strip("`\n ")
    if not normalized:
        return fallback
    normalized_lower = normalized.casefold()
    source_lower = source.casefold()
    has_orchestration_noise = any(
        term in normalized_lower and term not in source_lower
        for term in _ORCHESTRATION_TERMS
    )
    has_schedule_noise = any(
        pattern.search(normalized) and not pattern.search(source)
        for pattern in _SCHEDULE_NOISE_PATTERNS
    )
    if has_orchestration_noise or has_schedule_noise:
        logger.warning("Generated automation instruction added orchestration details; using direct fallback")
        return fallback
    if len(normalized) > max_length:
        logger.warning("Generated automation instruction exceeded the length limit; using direct fallback")
        return fallback
    return normalized


def _fallback_title(instruction: str) -> str:
    title = re.sub(r"\s+", " ", instruction).strip(" ，,。；;：:\"'“”")
    title = re.sub(r"^算一下", "计算", title)
    title = re.sub(r"^查一下", "查询", title)
    title = re.sub(r"^看一下", "查看", title)
    if title.startswith("提醒我") and len(title) > 3:
        title = f"{title[3:]}提醒"
    title = re.sub(
        r"^(发送|发|生成|整理|检查|汇总|总结|推送|发布|"
        r"备份|同步|扫描|清理|更新|导出|统计|记录)"
        r"(?:一次|一条|一句|一个|一份)",
        r"\1",
        title,
    )
    if title.startswith("发") and not title.startswith(("发送", "发布", "发现", "发起")):
        title = f"发送{title[1:]}"
    max_length = 20 if detect_instruction_language(instruction) == LANGUAGE["ZH"] else 60
    return title[:max_length] or "自动任务"


def _extract_json(content: str) -> Dict[str, Any]:
    normalized = re.sub(r"<think>[\s\S]*?</think>", "", content or "", flags=re.IGNORECASE).strip()
    fence_match = re.search(r"```(?:json)?\s*([\s\S]*?)```", normalized, flags=re.IGNORECASE)
    if fence_match:
        normalized = fence_match.group(1).strip()
    try:
        parsed = json.loads(normalized)
    except json.JSONDecodeError:
        object_match = re.search(r"\{[\s\S]*\}", normalized)
        if not object_match:
            raise
        parsed = json.loads(object_match.group(0))
    if not isinstance(parsed, dict):
        raise ValueError("Automation task content must be a JSON object.")
    return parsed


def _normalize_task_content(
    content: str,
    fallback: AutomationTaskContent,
    source: str,
) -> AutomationTaskContent:
    try:
        parsed = _extract_json(content)
        if set(parsed) != {"title", "instruction"}:
            raise ValueError("Automation task content must contain only title and instruction.")
        raw_instruction = str(parsed.get("instruction") or "")
        instruction = _normalize_model_output(
            raw_instruction,
            fallback.instruction,
            300,
            source=source,
        )
        if instruction == fallback.instruction and raw_instruction.strip() != fallback.instruction:
            return fallback
        source_language = detect_instruction_language(source)
        if detect_instruction_language(instruction) != source_language:
            logger.warning("Generated automation instruction changed the source language; using direct fallback")
            return fallback
        raw_title = str(parsed.get("title") or "")
        fallback_title = _fallback_title(instruction)
        title_max_length = 20 if source_language == LANGUAGE["ZH"] else 60
        title = _normalize_model_output(
            raw_title,
            fallback_title,
            title_max_length,
            source=source,
        )
        if title == fallback_title and raw_title.strip() != fallback_title:
            return fallback
        if detect_instruction_language(title) != source_language:
            logger.warning("Generated automation title changed the source language; using direct fallback")
            return fallback
        return AutomationTaskContent(title=title, instruction=instruction)
    except Exception as exc:
        logger.warning("Failed to parse structured automation task content, using direct fallback: %s", exc)
        return fallback
