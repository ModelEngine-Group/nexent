# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Format terminal metadata independently of launcher modules cached before Git sync."""
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import re
import tempfile

ENV_LINE = re.compile(r"^(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)=(.*)$")
SECRET_KEY = re.compile(r"password|passwd|secret|token|api[_-]?key|authorization|cookie|credential|app[_-]?key|jwt", re.I)


def notification_environment(home):
    """Read report credentials independently of product preflight availability."""
    env = dict(os.environ)
    for name in ("daily.env", "secrets.env"):
        path = Path(home) / "config" / name
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except (OSError, UnicodeError):
            continue
        for line in lines:
            match = ENV_LINE.fullmatch(line.strip())
            if match:
                key, value = match.groups()
                value = value.strip()
                if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
                    value = value[1:-1]
                if value:
                    env[key] = value
    return env


def notification_text(text, env):
    """Sanitize reading views while leaving raw receipts and Case evidence intact."""
    for value in sorted({str(value) for key, value in env.items()
                         if SECRET_KEY.search(key) and len(str(value)) >= 4}, key=len, reverse=True):
        text = text.replace(value, "[REDACTED]")
    return re.sub(r"(?i)(Bearer\s+)[A-Za-z0-9._~-]+", r"\1[REDACTED]", text)


def write_report(path, text):
    """Replace a report atomically so readers cannot observe a partial render."""
    path = Path(path)
    descriptor, temporary = tempfile.mkstemp(prefix=".report-", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as output:
            output.write(text)
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


def current_report(body, directory, summary, *, environment=None):
    """Refresh legacy or stale terminal metadata in the same report, without duplicating it."""
    context = notification_text("\n".join(terminal_context(directory, summary)),
                                os.environ if environment is None else environment)
    if context in body:
        return body
    section = re.compile(r"^## 终态与环境恢复\r?\n(?:\r?\n)*.*?(?=\r?\n\r?\n|\Z)", re.M | re.S)
    if section.search(body):
        body = section.sub(lambda _: context.rstrip("\n"), body, count=1)
    else:
        body = "# Nexent Daily 终态报告\n\n" + context + "\n" + body
    status = summary.get("status")
    if status:
        body = re.sub(r"^Status: [^\r\n]*", lambda _: "Status: " + status, body, count=1, flags=re.M)
    return body


def beijing_time(value):
    """Format only explicitly timezone-aware saved timestamps."""
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            return "未记录（原时间缺少时区）"
        return parsed.astimezone(timezone(timedelta(hours=8))).strftime("%Y-%m-%d %H:%M:%S +08:00")
    except (AttributeError, TypeError, ValueError):
        return "未记录"


def terminal_context(directory, summary, *, metadata_directory=None):
    """Describe a terminal outcome without mistaking restored config for verified recovery."""
    metadata = Path(metadata_directory) if metadata_directory is not None else Path(directory)

    def snapshot(name):
        try:
            value = json.loads((metadata / name).read_text(encoding="utf-8"))
            return value if isinstance(value, dict) else {}
        except (OSError, ValueError):
            return {}

    state, provenance = snapshot("status.json"), snapshot("provenance.json")
    restoration = snapshot("restoration.json")
    retry = snapshot("recovery.json")
    status = summary.get("status") or state.get("status") or "UNKNOWN"
    complete = summary.get("execution_complete")
    execution = "完整" if complete is True else "未完成" if complete is False else "未建立执行批次或未记录"
    reason = summary.get("error") or state.get("error")
    if not reason:
        if status == "PASSED":
            reason = "无"
        elif status == "FAILED":
            reason = "存在未通过用例或资产完整性问题，详见结果明细"
        else:
            reason = "未记录具体原因，请核查启动、执行及恢复日志"
    if restoration.get("status") == "NOT_REQUIRED":
        recovery = "未切换部署模式，无需执行完整 Local 恢复"
    elif state.get("local_restored_and_verified") is True:
        recovery = "Local 配置恢复及部署模式、服务检查通过"
    elif restoration.get("status") == "RESTORED":
        recovery = "Local 配置已还原；环境恢复检查未通过或尚未完成，环境可用性未验证"
    elif restoration.get("status") == "UNVERIFIED":
        recovery = "配置已还原，部署未完成，保留恢复标记"
    elif retry.get("status") == "PREPARED_FOR_REDEPLOY":
        recovery = "Local 配置已还原；待重新部署及恢复验证，前批恢复标记仍待处理"
    elif provenance.get("deployment_campaign") or (metadata / "deployment-plan.json").exists():
        recovery = "Local 恢复未完成或未验证，请检查恢复记录；不能认为环境已恢复可用"
    else:
        recovery = "未记录恢复验证证据；不据此判断环境已恢复可用"
    lines = ["## 终态与环境恢复", "", f"- 记录ID：`{metadata.name}`", f"- 批次终态：{status}",
             f"- 代码版本：`{provenance.get('head') or state.get('head') or '未记录'}`",
             f"- 开始时间：{beijing_time(state.get('started_at'))}",
             f"- 结束时间：{beijing_time(summary.get('finished_at') or state.get('finished_at'))}",
             f"- 执行完整性：{execution}", f"- 未完成或未通过原因：{reason}", f"- 环境恢复状态：{recovery}"]
    recovery_error = summary.get("recovery_error") or state.get("recovery_error")
    if recovery_error and recovery_error != reason:
        lines += [f"- Local 恢复错误：{recovery_error}"]
    if "planned" in summary:
        lines += [f"- 结果记录：{summary.get('recorded', '未记录')} / {summary['planned']}",
                  "- 用例结果：" + ", ".join(f"{key}={value}" for key, value in sorted(summary.get("counts", {}).items()))]
    if state.get("batch"):
        lines += [f"- 关联执行批次：`{state['batch']}`"]
    return lines + [""]
