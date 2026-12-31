# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Controlled Agent diagnostics shared by worker capture and historical reads."""

from nexent.consts.mcp_errors import (
    MCPConnectionFailure,
    classify_mcp_failure,
    iter_leaf_exceptions,
    mcp_failure_message,
)
from nexent.core.model_errors import ModelInvocationTerminalError, model_error_summary


_MESSAGES = {
    "MCPConnectionTimeoutError": (
        "MCP 服务连接超时，请检查服务状态和网络。",
        "MCP connection timed out. Check the service and network.",
    ),
    "MCPConnectionFailure": (
        "MCP 服务连接失败，请检查服务地址和网络。",
        "MCP connection failed. Check the endpoint and network.",
    ),
    "MCPToolTimeoutError": ("MCP 工具调用超时。", "MCP tool execution timed out."),
    "MCPToolNotFoundError": (
        "未找到配置的 MCP 工具，请刷新工具列表。",
        "Configured MCP tool not found. Refresh the tool list.",
    ),
    "UnsupportedAgentCoreConfig": (
        "当前执行核心不支持该智能体配置。",
        "Unsupported configuration for the selected Agent core.",
    ),
    "ModelOutputProtocolExhaustedError": (
        "模型输出格式校验失败，重试次数已用尽。",
        "Model output validation retries were exhausted.",
    ),
    "TimeoutError": ("智能体执行超时。", "Agent execution timed out."),
    "ConnectionRefusedError": ("服务拒绝连接。", "The service refused the connection."),
    "PermissionError": ("无权访问所需的文件或服务。", "Access to a required file or service was denied."),
    "FileNotFoundError": ("找不到执行所需的文件。", "A required file was not found."),
    "ModuleNotFoundError": ("执行环境缺少依赖模块。", "A required module is missing."),
    "SandboxExecutionChannelError": (
        "沙箱执行环境启动失败，请检查沙箱运行配置或宿主机兼容性。",
        "Sandbox execution environment failed to start. Check the sandbox runtime configuration and host compatibility.",
    ),
    "JIUWEN_CONFIGURATION_INVALID": (
        "Jiuwen 智能体配置无效或不受支持。",
        "The Jiuwen Agent configuration is invalid or unsupported.",
    ),
    "JIUWEN_PREPARATION_FAILED": (
        "智能体资源准备失败，请检查工具、技能和沙箱配置。",
        "Agent preparation failed. Check tools, skills and sandbox settings.",
    ),
    "JIUWEN_EXECUTION_FAILED": (
        "Jiuwen 智能体运行失败，请查看 Runtime 日志。",
        "Jiuwen Agent execution failed. Check the Runtime logs.",
    ),
    "JIUWEN_CLEANUP_FAILED": ("智能体资源释放失败。", "Agent resource cleanup failed."),
    "JIUWEN_TERMINAL_MISSING": ("智能体未返回最终结果。", "The Agent did not return a final result."),
    "runner_completion_timeout": ("等待智能体执行完成超时。", "Timed out waiting for Agent completion."),
    "runner_task_loop_unavailable": ("智能体任务调度启动失败。", "The Agent task loop could not start."),
    "runner_round_limit": ("智能体已达到执行轮数上限。", "The Agent reached its execution round limit."),
    "runner_no_progress": (
        "智能体连续多轮未取得进展。",
        "The Agent stopped after repeated attempts without progress.",
    ),
}


def known_failure(name, lang):
    """Resolve only documented types or codes, never the original exception message."""
    messages = _MESSAGES.get(name) if isinstance(name, str) else None
    if messages:
        return messages[0 if lang == "zh" else 1]
    return None


def known_mcp_message(message, lang):
    """Match only explicit MCP markers used by older workers."""
    if not isinstance(message, str):
        return None
    text = message.removeprefix("Error in agent_run_thread: ")
    if text.startswith(("MCP connection timed out after ", "MCP session startup timed out")):
        return known_failure("MCPConnectionTimeoutError", lang)
    if text.startswith("MCP tool request timed out after "):
        return known_failure("MCPToolTimeoutError", lang)
    if text.startswith("Couldn't connect to the MCP server") or (
        text.startswith("MCP server ") and " (transport=" in text and text.endswith(") failed")
    ):
        return known_failure("MCPConnectionFailure", lang)
    return None


def worker_failure_reason(failure, error, lang):
    """Prefer typed causes to generic terminal errors from an adapter."""
    lang = "zh" if isinstance(lang, str) and lang.lower().startswith("zh") else "en"
    fallback = None
    if failure is not None:
        for cause in iter_leaf_exceptions(failure):
            if isinstance(cause, MCPConnectionFailure):
                category, _ = classify_mcp_failure(cause)
                if category:
                    return mcp_failure_message(category, lang)
            if isinstance(cause, ModelInvocationTerminalError):
                return model_error_summary(cause.error_code, lang)
            reason = known_failure(type(cause).__name__, lang)
            if reason:
                return reason
            if cause.__cause__ is None and cause.__context__ is None:
                if cause.args and (reason := known_mcp_message(cause.args[0], lang)):
                    return reason
                if type(cause) in (RuntimeError, TypeError, ValueError, KeyError, AttributeError, OSError):
                    fallback = type(cause).__name__
    if error is not None:
        if error.category.startswith("MODEL_"):
            from nexent.core.model_service.errors import model_error_message

            # Normalize the category without including provider text or arbitrary parameter names.
            safe = error.model_copy(update={"message_source": "system", "parameter_name": None, "http_status": None})
            return model_error_message(safe, lang)
        if error.category.startswith("mcp_"):
            return mcp_failure_message(error.category[4:], lang)
        reason = known_failure(error.diagnostic_code, lang) or known_failure(error.category, lang)
        if reason:
            return reason
    if fallback:
        if lang == "zh":
            return f"智能体运行失败（{fallback}）。请按会话 ID 和开始时间查看 Runtime 日志。"
        return f"Agent execution failed ({fallback}). Check the Runtime logs using the conversation ID and start time."
    return None
