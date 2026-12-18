# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Business-neutral actions classified by an injected host policy."""

import ast
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class HostToolAction:
    tool_name: str
    arguments: dict[str, Any]
    requires_interaction: bool = False


class HostActionError(ValueError):
    """A controlled host-policy reason suitable for protocol repair."""

    def __init__(self, reason: str):
        self.reason = reason
        super().__init__(reason)


def validate_host_action_code(code: str) -> None:
    """Enforce a single literal call without knowing any product tool names."""
    tree = ast.parse(code)
    if (len(tree.body) != 1 or not isinstance(tree.body[0], ast.Expr)
            or not isinstance(tree.body[0].value, ast.Call)
            or not isinstance(tree.body[0].value.func, ast.Name)):
        raise HostActionError("host_action_mixed_code")
    call = tree.body[0].value
    try:
        for argument in [*call.args, *(keyword.value for keyword in call.keywords)]:
            ast.literal_eval(argument)
    except (ValueError, TypeError, SyntaxError, RecursionError) as error:
        raise HostActionError("host_action_nonliteral_arguments") from error
    if any(keyword.arg is None for keyword in call.keywords):
        raise HostActionError("host_action_expanded_arguments")
