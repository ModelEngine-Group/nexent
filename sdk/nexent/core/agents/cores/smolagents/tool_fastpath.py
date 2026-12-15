# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Restricted official-tool actions with deferred ordinary executor creation."""

from __future__ import annotations

import ast
import json
import threading
from collections.abc import Callable, Mapping
from types import ModuleType
from typing import Any

from smolagents.default_tools import FinalAnswerTool
from smolagents.local_python_executor import LocalPythonExecutor

from nexent.core.agents.output.python_actions import is_delegation_action, parallel_delegation_targets
from nexent.core.agents.sandbox.execution_policy import (
    OFFICIAL_FASTPATH_TOOL_CLASSES as OFFICIAL_FASTPATH_TOOL_CLASSES,
)
from nexent.core.agents.sandbox.execution_policy import (
    official_fastpath_tools as official_fastpath_tools,
)
from nexent.core.tools.knowledge_base_search_tool import KnowledgeBaseSearchTool


_INTERNAL_VARIABLES = frozenset({"__name__", "_operations_count", "_print_outputs"})
_JSON_FUNCTIONS = {"loads": json.loads, "dumps": json.dumps}
_MAX_KNOWLEDGE_QUERIES = 8


def _json_import_target(value: Any) -> str | None:
    """Identify real JSON functions and the interpreter's safe module copy."""
    if type(value) is ModuleType:
        members = vars(value)
        module_name = members.get("__name__")
        if type(module_name) is str and module_name == "json" and all(
            members.get(name) is function for name, function in _JSON_FUNCTIONS.items()
        ):
            return "json"
    for name, function in _JSON_FUNCTIONS.items():
        if value is function:
            return f"json.{name}"
    return None


def _json_import_bindings(statement: ast.AST) -> dict[str, str]:
    """Describe only the explicitly admitted JSON import forms."""
    if isinstance(statement, ast.Import) and all(alias.name == "json" for alias in statement.names):
        return {alias.asname or alias.name: "json" for alias in statement.names}
    if (
        isinstance(statement, ast.ImportFrom) and statement.module == "json" and statement.level == 0
        and all(alias.name in _JSON_FUNCTIONS for alias in statement.names)
    ):
        return {alias.asname or alias.name: f"json.{alias.name}" for alias in statement.names}
    return {}


def is_simple_whitelisted_action(
    code: str, allowed_tool_names: set[str], variables: Mapping[str, Any],
    imports: Mapping[str, str] | None = None,
    *, knowledge_search_names: frozenset[str] = frozenset(),
    delegate_names: frozenset[str] = frozenset(),
    parallel_delegation: bool = False,
) -> bool:
    """Admit a complete positive grammar before executing any part of an action."""
    if not isinstance(code, str) or len(code.encode("utf-8")) > 65536:
        return False
    try:
        tree = ast.parse(code)
    except (SyntaxError, ValueError, RecursionError):
        return False
    if not tree.body or len(tree.body) > 64 or sum(1 for _ in ast.walk(tree)) > 1000:
        return False
    knowledge_search_names = knowledge_search_names & allowed_tool_names
    delegate_names = delegate_names & allowed_tool_names
    reserved = allowed_tool_names | {"print", "final_answer"} | _INTERNAL_VARIABLES
    if parallel_delegation and any(
        isinstance(node, ast.Name) and node.id == "parallel_executor" for node in ast.walk(tree)
    ):
        # Only one literal batch of bound collaborators is eligible. Local variables
        # can shadow tools when the interpreter resolves the tuple's first element.
        if "parallel_executor" in variables or "print" in variables:
            return False
        if any(isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store)
               and (node.id in reserved or node.id.startswith("__") or node.id in (imports or {}))
               for node in ast.walk(tree)):
            return False
        return bool(parallel_delegation_targets(code, delegate_names - variables.keys()))
    if delegate_names and any(
        isinstance(node, ast.Name) and node.id in delegate_names for node in ast.walk(tree)
    ) and not is_delegation_action(code, delegate_names):
        return False
    available = set(variables) - _INTERNAL_VARIABLES
    assigned: set[str] = set()
    bindings = {
        name: target for name, target in (imports or {}).items()
        if _json_import_target(variables.get(name)) == target
    }

    def json_call(node: ast.Call) -> bool:
        function = node.func
        if isinstance(function, ast.Name):
            return bindings.get(function.id) in {"json.loads", "json.dumps"}
        return (
            isinstance(function, ast.Attribute) and isinstance(function.value, ast.Name)
            and bindings.get(function.value.id) == "json" and function.attr in _JSON_FUNCTIONS
        )

    def basic(value: Any, seen: set[int], depth: int = 0) -> bool:
        if depth > 32:
            return False
        if type(value) in {str, int, float, bool, bytes, type(None)}:
            return True
        if type(value) not in {list, tuple, dict} or id(value) in seen:
            return False
        seen = seen | {id(value)}
        children = (*value.keys(), *value.values()) if type(value) is dict else value
        return all(basic(item, seen, depth + 1) for item in children)

    def data(node: ast.AST) -> bool:
        if isinstance(node, ast.Constant):
            return basic(node.value, set())
        if isinstance(node, ast.Name):
            return (
                node.id not in reserved and node.id not in bindings and not node.id.startswith("__")
                and node.id in available
                and (node.id in assigned or basic(variables[node.id], set()))
            )
        if isinstance(node, (ast.List, ast.Tuple)):
            return all(data(item) for item in node.elts)
        if isinstance(node, ast.Dict):
            return all(
                isinstance(key, ast.Constant) and basic(key.value, set()) and data(value)
                for key, value in zip(node.keys, node.values)
            )
        if isinstance(node, ast.UnaryOp):
            return (
                isinstance(node.op, (ast.UAdd, ast.USub))
                and isinstance(node.operand, ast.Constant)
                and type(node.operand.value) in {int, float}
            )
        if isinstance(node, ast.Call):
            return json_call(node) and call(node, False)
        return False

    def is_knowledge_call(node: ast.AST) -> bool:
        return (
            isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
            and node.func.id in knowledge_search_names and call(node, False)
        )

    def call(node: ast.Call, terminal: bool) -> bool:
        print_call = False
        if not json_call(node):
            if not isinstance(node.func, ast.Name):
                return False
            name = node.func.id
            if name not in allowed_tool_names | {"print", "final_answer"}:
                return False
            if name in variables:
                return False
            if name == "final_answer" and not terminal:
                return False
            if name in delegate_names:
                if len(node.args) + len(node.keywords) != 1:
                    return False
                if node.keywords and node.keywords[0].arg != "task":
                    return False
                task = node.args[0] if node.args else node.keywords[0].value
                return isinstance(task, ast.Constant) and type(task.value) is str
            print_call = name == "print"
        return all(data(arg) or (
            print_call and isinstance(arg, ast.Call) and isinstance(arg.func, ast.Name)
            and arg.func.id in knowledge_search_names | delegate_names and call(arg, False)
        ) for arg in node.args) and all(
            keyword.arg is not None and data(keyword.value) for keyword in node.keywords
        )

    def bind(target: ast.AST) -> bool:
        if not isinstance(target, ast.Name):
            return False
        name = target.id
        if name in reserved or name in bindings or name.startswith("__"):
            return False
        available.add(name)
        assigned.add(name)
        return True

    def knowledge_batch(loop: ast.For) -> bool:
        # Admit only a fixed number of strings and one trusted search per iteration.
        if (
            not knowledge_search_names or loop.orelse
            or not isinstance(loop.iter, (ast.List, ast.Tuple))
            or not 1 <= len(loop.iter.elts) <= _MAX_KNOWLEDGE_QUERIES
            or not all(isinstance(item, ast.Constant) and type(item.value) is str for item in loop.iter.elts)
            or not bind(loop.target)
        ):
            return False
        searches = 0
        for statement in loop.body:
            if isinstance(statement, ast.Assign):
                if len(statement.targets) != 1 or not is_knowledge_call(statement.value) or not bind(statement.targets[0]):
                    return False
                searches += 1
            elif isinstance(statement, ast.Expr) and isinstance(statement.value, ast.Call):
                expression = statement.value
                if is_knowledge_call(expression):
                    searches += 1
                elif isinstance(expression.func, ast.Name) and expression.func.id == "print" and call(expression, False):
                    searches += sum(is_knowledge_call(arg) for arg in expression.args)
                else:
                    return False
            else:
                return False
        return searches == 1

    batch_seen = False
    for index, statement in enumerate(tree.body):
        if isinstance(statement, (ast.Import, ast.ImportFrom)):
            imported = _json_import_bindings(statement)
            if len(imported) != len(statement.names) or any(
                name in reserved or name == "super" or name.startswith("__") for name in imported
            ):
                return False
            if any(
                name in variables and name not in bindings and not basic(variables[name], set())
                for name in imported
            ):
                return False
            bindings.update(imported)
            available.difference_update(imported)
            assigned.difference_update(imported)
        elif isinstance(statement, ast.Assign):
            value = statement.value
            if not (call(value, False) if isinstance(value, ast.Call) else data(value)):
                return False
            if len(statement.targets) != 1 or not bind(statement.targets[0]):
                return False
        elif isinstance(statement, ast.For):
            if batch_seen or not knowledge_batch(statement):
                return False
            batch_seen = True
        elif isinstance(statement, ast.Expr):
            value = statement.value
            if not isinstance(value, ast.Call) or not call(value, index == len(tree.body) - 1):
                return False
        else:
            return False
    return True


class DeferredToolExecutor:
    """Reuse local interpreter state until the first ordinary action is needed."""

    def __init__(
        self,
        create_executor: Callable[[], Any],
        release_executor: Callable[[Any], None],
        allowed_tools: Mapping[str, Any],
        stop_event: threading.Event | None = None,
        *, delegates: Mapping[str, Any] | None = None,
        parallel_executor: Any = None,
    ) -> None:
        self.local = LocalPythonExecutor(additional_authorized_imports=["json"])
        self.remote: Any = None
        self._create_executor = create_executor
        self._release_executor = release_executor
        self._allowed_tools = dict(allowed_tools)
        self._parallel_executor = parallel_executor
        self._delegate_names = frozenset(delegates or {})
        self._allowed_tools.update(delegates or {})
        self.knowledge_search_names = frozenset(
            name for name, tool in allowed_tools.items() if type(tool) is KnowledgeBaseSearchTool
        )
        self._tools: dict[str, Any] = {}
        self._variable_names: set[str] = set()
        self._imports: dict[str, str] = {}
        self._stop_event = stop_event
        self._lock = threading.RLock()
        self._closed = False

    @property
    def container(self) -> Any:
        """Expose an acquired container without triggering initialization."""
        return getattr(self.remote, "container", None)

    @property
    def _nexent_backend(self) -> str:
        """Report the backend actually executing the current action."""
        return "local" if self.remote is None else getattr(self.remote, "_nexent_backend", "unknown")

    @property
    def state(self) -> dict[str, Any]:
        """Expose interpreter diagnostics without retrieving remote user state."""
        return self.local.state if self.remote is None else getattr(self.remote, "state", {})

    def _check_active(self) -> None:
        if self._closed:
            raise RuntimeError("Deferred tool executor is closed")
        if self._stop_event is not None and self._stop_event.is_set():
            raise RuntimeError("Agent execution cancelled")

    def send_tools(self, tools: dict[str, Any]) -> None:
        with self._lock:
            self._check_active()
            self._tools = dict(tools)
            admitted = {
                name: tool for name, tool in tools.items()
                if self._allowed_tools.get(name) is tool
            }
            if self._parallel_executor is not None and tools.get("parallel_executor") is self._parallel_executor:
                admitted["parallel_executor"] = self._parallel_executor
            final_answer = tools.get("final_answer")
            if type(final_answer) is FinalAnswerTool:
                admitted["final_answer"] = final_answer
            self.local.send_tools(admitted)
            if self.remote is not None:
                self.remote.send_tools(tools)

    def send_variables(self, variables: dict[str, Any]) -> None:
        with self._lock:
            self._check_active()
            self._variable_names.update(set(variables) - _INTERNAL_VARIABLES)
            self.local.send_variables(variables)
            if self.remote is not None:
                self.remote.send_variables(variables)

    def export_user_variables(self) -> dict[str, Any]:
        """Keep aliases while omitting tool objects and interpreter-owned buffers."""
        imports = self._active_imports()
        return {
            name: self.local.state[name]
            for name in self._variable_names
            if name in self.local.state
            and name not in imports
            and all(self.local.state[name] is not tool for tool in self._tools.values())
        }

    def _active_imports(self) -> dict[str, str]:
        """Drop bindings replaced by subsequently supplied run variables."""
        return {
            name: target for name, target in self._imports.items()
            if _json_import_target(self.local.state.get(name)) == target
        }

    def __call__(self, code: str) -> Any:
        return self.execute(code)

    def execute_with_trace(self, code: str, *, capture_output: bool = True) -> Any:
        """Expose code-only tracing without coupling the sandbox to an Agent Core."""
        return self.execute(code, trace_execution=True, capture_output=capture_output)

    def execute(self, code: str, *, trace_execution: bool = False, capture_output: bool = True) -> Any:
        """Time only the selected code invocation after executor preparation."""
        from nexent.core.agents.sandbox.execution import _execute_with_tool_context

        trace_options = {} if capture_output else {"capture_output": False}
        with self._lock:
            self._check_active()
            if self.remote is None:
                allowed = {
                    name for name, tool in self._allowed_tools.items()
                    if self._tools.get(name) is tool
                }
                # final_answer is a framework primitive only when its real tool is bound.
                admitted = is_simple_whitelisted_action(
                    code, allowed, self.local.state, self._active_imports(),
                    knowledge_search_names=self.knowledge_search_names,
                    delegate_names=self._delegate_names,
                    parallel_delegation=(
                        self._parallel_executor is not None
                        and self._tools.get("parallel_executor") is self._parallel_executor
                    ),
                )
                if admitted and any(
                    isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "final_answer"
                    for node in ast.walk(ast.parse(code))
                ):
                    admitted = type(self._tools.get("final_answer")) is FinalAnswerTool
                if admitted:
                    statements = ast.parse(code).body
                    self._variable_names.update(
                        node.id for statement in statements for node in ast.walk(statement)
                        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store)
                    )
                    import_names = set(self._imports)
                    for statement in statements:
                        import_names.update(_json_import_bindings(statement))
                    try:
                        if trace_execution:
                            return _execute_with_tool_context(
                                self.local, code, trace_execution=True, **trace_options,
                            )
                        return self.local(code)
                    finally:
                        # Retain only bindings actually established before a local error.
                        self._imports = {
                            name: target for name in import_names
                            if (target := _json_import_target(self.local.state.get(name))) is not None
                        }
                executor = self._create_executor()
                try:
                    self._check_active()
                    executor.send_tools(self._tools)
                    executor.send_variables(self.export_user_variables())
                    self._check_active()
                    imports = self._active_imports()
                    if imports:
                        source = "\n".join(
                            f"import json as {name}" if target == "json"
                            else f"from json import {target.removeprefix('json.')} as {name}"
                            for name, target in sorted(imports.items())
                        )
                        _execute_with_tool_context(executor, source)
                        self._check_active()
                except BaseException:
                    self._release_executor(executor)
                    raise
                self.remote = executor
            if trace_execution:
                return _execute_with_tool_context(
                    self.remote, code, trace_execution=True, **trace_options,
                )
            return _execute_with_tool_context(self.remote, code)

    def cleanup(self) -> None:
        """Release initialized resources once; never initialize during cleanup."""
        with self._lock:
            if self._closed:
                return
            self._closed = True
            if self.remote is not None:
                self._release_executor(self.remote)
