# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Controlled diagnostics shared by the two tool execution paths."""

from httpx import TimeoutException
from jsonschema import ValidationError

from nexent.consts.mcp_errors import classify_mcp_failure, iter_leaf_exceptions, mcp_failure_message


def tool_trace_message(error, *, source, name, lang):
    """Render only fixed messages, never inherited provider or collaborator payloads."""
    chinese = isinstance(lang, str) and lang.lower().startswith("zh")
    return resource_details(error, list(iter_leaf_exceptions(error)), source, name, chinese)[2]


def resource_details(error, chain, source, name, chinese):
    timeout = any(isinstance(item, (TimeoutError, TimeoutException)) for item in chain)
    invalid = any(isinstance(item, ValidationError) for item in chain)
    detail = "timeout" if timeout else "invalid_arguments" if invalid else "execution_error"
    retryable = timeout
    if source == "mcp" and not invalid:
        category, _ = ("timeout", None) if timeout else classify_mcp_failure(error)
        if category:
            detail = category
            message = mcp_failure_message(category, "zh" if chinese else "en")
            retryable = category in {"timeout", "connection_refused", "connection_dropped", "dns_failure"}
        else:
            message = (
                "MCP 工具执行失败，请检查该工具的服务日志。"
                if chinese
                else "MCP tool execution failed. Check its service logs."
            )
    else:
        messages = {
            "timeout": (
                "执行超时，请检查服务响应和超时配置。",
                "Execution timed out. Check the service response and timeout settings.",
            ),
            "invalid_arguments": ("调用参数不符合工具定义。", "Arguments do not match the tool schema."),
            "execution_error": (
                "执行失败，请检查该资源的运行日志。",
                "Execution failed. Check the resource's runtime logs.",
            ),
        }
        message = messages[detail][0 if chinese else 1]
        if detail == "execution_error":
            directory = source == "tool" and name == "list_directory"
            reasons = (
                (
                    FileNotFoundError,
                    "指定的目录不存在，请检查目录路径。" if directory else "所需文件不存在，请检查附件、Skill 或工作目录。",
                    "The directory does not exist. Check the directory path." if directory
                    else "A required file is missing. Check attachments, Skill files and the workspace.",
                ),
                (
                    NotADirectoryError,
                    "指定的路径不是目录，请检查目录路径。",
                    "The specified path is not a directory. Check the directory path.",
                ),
                (
                    PermissionError,
                    "缺少访问所需文件或服务的权限。",
                    "Permission to access a required file or service was denied.",
                ),
                (
                    ImportError,
                    "执行环境缺少依赖模块，请检查环境配置。",
                    "A required dependency is unavailable. Check the execution environment.",
                ),
                (
                    TypeError,
                    "参数类型或工具函数签名不匹配。",
                    "Argument types do not match the tool function signature.",
                ),
            )
            for kind, zh, en in reasons:
                if any(isinstance(item, kind) for item in chain):
                    message = (zh if chinese else en) + f" [{kind.__name__}]"
                    break
    return detail, retryable, message
