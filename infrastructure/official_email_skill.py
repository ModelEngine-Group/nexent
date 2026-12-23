# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Per-operation configuration for the bundled email Skill."""

import re

from contracts.errors.exceptions import ValidationError
from infrastructure.shared_tool_configuration import _public_values, _sensitive, _specs

EMAIL_OPERATIONS = {
    "get_email": ("email_receive", "Receive email", "收信", ("imap_server", "imap_port", "username", "password")),
    "send_email": ("email_send", "Send email", "发信", ("smtp_server", "username", "password")),
}
_RECEIVE_INTENT = re.compile(
    r"收信|查收|收件|收到|(?:查看|读取|读|获取|检索|搜索|查询|查找|筛选).*邮件|\b(?:inbox|imap|receive|fetch|read|retrieve|check|search)\b", re.I,
)
_SEND_INTENT = re.compile(r"发信|发邮件|发一封|发送|寄信|回信|回复|转发|\b(?:smtp|send|sending|reply|respond|forward)\b", re.I)


def email_operations_for_requirement(query, verified):
    """Use the requirement wording and verified Tool evidence to scope operation defaults."""
    requested = {
        name for name, pattern in (("get_email", _RECEIVE_INTENT), ("send_email", _SEND_INTENT))
        if pattern.search(query)
    }
    return requested or set(verified)


def email_runtime_description(available_tools, language):
    """Describe the actual registered operations for a version-scoped email binding."""
    enabled = ", ".join(name for name in EMAIL_OPERATIONS if name in available_tools)
    if language == "zh":
        return (f"当前智能体已启用的邮件工具：{enabled or '无'}。"
                "只调用这些工具。遇到未启用的邮件操作，直接告知用户，禁止尝试使用脚本或环境变量执行。")
    return (f"Email tools enabled for this agent: {enabled or 'none'}. "
            "Call only these tools. If an email operation is unavailable, tell the user directly. "
            "Do not use scripts or environment variables to execute it.")


def project_email_configuration(tools, selected):
    """Project independent, redacted field groups onto the existing Skill form."""
    schemas, values, configured = [], {}, []
    for tool, saved in tools:
        prefix, label_en, label_zh, required = EMAIL_OPERATIONS[tool["name"]]
        flag = f"{prefix}_enabled"
        values[flag] = tool["tool_id"] in selected
        schemas.append({"name": flag, "type": "boolean", "required": False, "value": values[flag],
                        "description_en": label_en, "description_zh": label_zh})
        public, secret_fields = _public_values(tool, saved)
        for name, spec in _specs(tool).items():
            key = f"{prefix}__{name}"
            if name in public:
                values[key] = public[name]
            if name in secret_fields:
                configured.append(key)
            schemas.append({
                "name": key, "type": {"integer": "number", "float": "number"}.get(spec.get("type"), spec.get("type", "string")),
                "required": name in required, "sensitive": _sensitive(name) or name in secret_fields,
                "configured": name in secret_fields, "value": public.get(name),
                "depends_on": flag,
                **({"constraints": spec["constraints"]} if spec.get("constraints") else {}),
                "description_en": spec.get("description"), "description_zh": spec.get("description_zh"),
            })
    return schemas, values, configured


def email_binding_changes(tools, selected, submitted):
    """Resolve explicit switches and route a patch to its own Tool."""
    recognized, result = set(), {}
    for tool in tools:
        tool_id = tool["tool_id"]
        prefix = EMAIL_OPERATIONS[tool["name"]][0]
        flag = f"{prefix}_enabled"
        group = f"{prefix}__"
        recognized.add(flag)
        enabled = submitted.get(flag, tool_id in selected)
        if not isinstance(enabled, bool):
            raise ValidationError("Email operation selection must be a boolean")
        keys = {key for key in submitted if key.startswith(group)}
        recognized.update(keys)
        if enabled:
            result[tool_id] = {key.removeprefix(group): submitted[key] for key in keys}
        elif keys:
            raise ValidationError("Email settings require selecting their operation")
    if submitted.keys() - recognized:
        raise ValidationError("Unknown or unavailable email configuration field")
    if not result:
        raise ValidationError("Select at least one email operation")
    return result


def validate_email_tool_parameters(tool, params):
    """Require real connection settings for an email operation selected via Skill."""
    required = EMAIL_OPERATIONS[tool["name"]][3]
    specs = _specs(tool)
    for name in required:
        value = params.get(name, specs.get(name, {}).get("default"))
        if value is None or isinstance(value, str) and not value.strip():
            raise ValidationError(f"Missing email Tool configuration field: {name}")


def ready_email_tool_refs(resource, bound_params, selected):
    """Return only explicitly approved and configured email dependencies."""
    selected_refs = {f"tool:{tool_id}" for tool_id in selected or []}
    return {
        ref for name, ref in resource.get("email_tool_refs", {}).items()
        if ref in selected_refs and isinstance(bound_params.get(ref), dict)
        and all(bound_params[ref].get(field) for field in EMAIL_OPERATIONS[name][3])
    }
