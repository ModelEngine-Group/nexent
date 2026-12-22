# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Keep administration local and inference on the signed AgentOS boundary."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from contracts.errors.exceptions import ModelProviderError
from agentos.errors import RuntimeServiceUnavailableError
from management.services.model import runtime_api as client
from management.services.model import commands

USER = "operator"
TENANT = "tenant"
DEFINITION = {"model_name": "chat-model", "model_type": "llm", "display_name": "Chat"}


@pytest.mark.parametrize("batch,skip", [(False, False), (False, True), (True, False)])
async def test_management_creates_locally_and_binds_only_new_ids(mocker, batch, skip):
    create = mocker.patch.object(commands.registry, "batch_create_models_for_tenant" if batch else
                                 "create_model_for_tenant", return_value=[7, 8, 7])
    binding = mocker.patch.object(commands, "run_blocking", return_value=["llm"])
    if batch:
        result = await commands.batch_create_models_for_tenant(
            USER, TENANT, {"api_key": "", "models": [DEFINITION], "provider": "openai", "type": "llm"})
    else:
        result = await commands.create_model_for_tenant(USER, TENANT, DEFINITION, skip_default_backfill=skip)
    actor, tenant, payload = create.await_args.args
    assert (actor, tenant) == (USER, TENANT)
    assert (payload["models"] if batch else [payload]) == [DEFINITION]
    if skip:
        binding.assert_not_awaited()
        assert result == {"auto_configured_defaults": []}
    else:
        binding.assert_awaited_once_with("model-default-bindings", commands._backfill_default_model_slots,
            USER, TENANT, new_model_ids={7, 8}, lane="control-io", owner="management")
        assert result == {"auto_configured_defaults": ["llm"]}


async def test_local_patches_preserve_actor_and_reject_ownership(mocker):
    one = mocker.patch.object(commands.registry, "update_single_model_for_tenant")
    batch = mocker.patch.object(commands.registry, "batch_update_models_for_tenant")
    change = {"temperature": 0, "top_p": 0.75}
    await commands.update_single_model_for_tenant(USER, TENANT, "Chat", change)
    await commands.batch_update_models_for_tenant(USER, TENANT, [{"model_id": 7, **change}])
    one.assert_awaited_once_with(USER, TENANT, "Chat", change)
    batch.assert_awaited_once_with(USER, TENANT, [{"model_id": 7, **change}])
    with pytest.raises(ValueError):
        await commands.update_single_model_for_tenant(USER, TENANT, "Chat", {"tenant_id": "other"})
    assert one.await_count == 1


@pytest.mark.parametrize("error", [LookupError("secret"), ValueError("secret"), ModelProviderError(429, "secret")])
async def test_local_errors_preserve_category_without_provider_detail(mocker, error):
    remove = mocker.patch.object(commands.registry, "delete_model_for_tenant", side_effect=error)
    with pytest.raises(type(error)) as caught:
        await commands.delete_model_for_tenant(USER, TENANT, "Chat")
    remove.assert_awaited_once_with(USER, TENANT, "Chat")
    assert "secret" not in str(caught.value)
    if isinstance(error, ModelProviderError):
        assert caught.value.upstream_status == 429


@pytest.mark.parametrize("count", [False, -1, "1", None, 0])
async def test_tenant_deactivation_validates_scoped_result(mocker, count):
    task = mocker.patch.object(commands, "run_blocking", return_value=count)
    if type(count) is int and count == 0:
        assert await commands.deactivate_tenant_models(USER, TENANT) == 0
    else:
        with pytest.raises(RuntimeServiceUnavailableError):
            await commands.deactivate_tenant_models(USER, TENANT)
    assert task.await_args.args[2:] == (USER, TENANT)


async def test_discovery_and_health_keep_local_scope_and_redact(mocker):
    discover = mocker.patch.object(commands.registry, "create_provider_models_for_tenant",
        return_value={"models": [{"api_key": "secret", "name": "chat"}]})
    listed = mocker.patch.object(commands.registry, "list_provider_models_for_tenant", return_value=["chat"])
    check = mocker.patch.object(commands.health, "check_model_connectivity",
        return_value={"connectivity": False, "error": "secret"})
    data = await commands.create_provider_models_for_tenant(
        TENANT, {"provider": "openai", "base_url": "https://model.example", "ssl_verify": False}, user_id=USER)
    assert data == {"models": [{"name": "chat"}]}
    assert discover.await_args.args[0] == TENANT
    assert discover.await_args.args[1]["ssl_verify"] is False
    assert await commands.list_provider_models_for_tenant(TENANT, "openai", "llm", user_id=USER) == ["chat"]
    listed.assert_awaited_once_with(TENANT, "openai", "llm")
    result = await commands.check_model_connectivity("Chat", TENANT, "llm", user_id=USER, persist_status=False)
    check.assert_awaited_once_with("Chat", TENANT, "llm", persist_status=False, user_id=USER)
    assert result == {"connectivity": False, "error": "Model connectivity check failed"}


@pytest.mark.parametrize("output", [None, [], [[1.0], [2.0]], [""], [[]], [[True]], [[float("nan")]]])
async def test_embedding_client_rejects_malformed_provider_output(mocker, output):
    transport = mocker.patch.object(client, "_model_client").return_value
    transport.invoke_model = AsyncMock(return_value=SimpleNamespace(output=output))
    with pytest.raises(RuntimeServiceUnavailableError, match="Invalid AgentOS query embedding"):
        await client.embed_query(model_id=7, query="question", user_id=USER, tenant_id=TENANT, revision="r2")
    payload, actor, tenant = transport.invoke_model.await_args.args
    assert (payload.model_id, payload.expected_revision, payload.input, actor, tenant) == (7, "r2", ["question"], USER, TENANT)


def test_worker_model_calls_preserve_scope_and_filter_hidden_reasoning(mocker):
    transport = mocker.patch.object(client, "_model_client").return_value
    transport.invoke_model = AsyncMock(
        side_effect=[SimpleNamespace(output={"content": "<think>internal</think> answer "}),
                     SimpleNamespace(output=[[0.125, 0.25]])],
    )
    assert client.invoke_chat_prompt_in_worker(
        model_id=7, system_prompt="system", user_prompt="question", user_id=USER, tenant_id=TENANT,
    ) == "answer"
    assert client.embed_query_in_worker(model_id=8, query="question", user_id=USER, tenant_id=TENANT) == [0.125, 0.25]
    chat, embedding = transport.invoke_model.await_args_list
    request, actor, tenant = chat.args
    assert (actor, tenant, request.model_id) == (USER, TENANT, 7)
    assert [(message.role, message.content) for message in request.input] == [("system", "system"), ("user", "question")]
    assert (request.options.temperature, request.options.top_p) == (0.3, 0.95)
    assert (embedding.args[0].model_id, *embedding.args[1:]) == (8, USER, TENANT)


def test_management_owns_commands_and_agentos_exposes_only_execution():
    from agentos.protocol import OPERATIONS_BY_PATH
    from web.agentos_client import AgentOSClient

    assert not hasattr(AgentOSClient, "model_command")
    prefix = "/internal/agentos/v1/model/"
    assert {path.removeprefix(prefix) for path in OPERATIONS_BY_PATH if path.startswith(prefix)} == {
        "get", "list", "invoke", "probe",
    }


def test_model_services_do_not_import_the_other_process():
    import ast
    from pathlib import Path

    backend = Path(__file__).resolve().parents[3] / "backend"
    for directory, forbidden in (("management/services/model", "runtime"), ("runtime/model", "management")):
        for path in (backend / directory).rglob("*.py"):
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if isinstance(node, (ast.ImportFrom, ast.Import)):
                    module = getattr(node, "module", None)
                    for alias in node.names:
                        name = f"{module}.{alias.name}" if module else alias.name
                        assert name.removeprefix("backend.").split(".")[0] != forbidden, (path, name)


@pytest.mark.parametrize("variant", ["ok", "missing", "other", "deleted", "mismatch"])
async def test_management_catalog_reads_only_authorized_metadata(mocker, variant):
    from agentos.protocol import ModelListQuery
    from management.services.model import metadata
    from nexent.storage.errors import NotFound, ScopeDenied

    row = dict(model_id=12, tenant_id=TENANT, delete_flag="N", model_name="embed", model_repo="repo",
               model_type="embedding", max_tokens=768, update_time="2026-12-01 09:30:00", api_key="secret")
    if variant == "other":
        row["tenant_id"] = "another"
    if variant == "deleted":
        row["delete_flag"] = "Y"
    if variant == "mismatch":
        row["model_id"] = 13
    lookup = mocker.patch.object(metadata, "run_blocking", return_value=None if variant == "missing" else row)
    if variant != "ok":
        with pytest.raises(NotFound if variant == "missing" else ScopeDenied):
            await metadata.get_model(12, USER, TENANT)
        return
    model = await metadata.get_model(12, USER, TENANT)
    assert model.embedding_dimensions == 768 and model.qualified_name == "repo/embed"
    assert model.revision == "2026-12-01T09:30:00"
    assert "secret" not in model.model_dump_json()
    _, operation, model_id, actor = lookup.await_args.args
    assert operation is metadata.read_management_metadata
    assert (model_id, actor.user_id, actor.tenant_id) == (12, USER, TENANT)
    lookup.return_value = SimpleNamespace(items=[row], next_cursor="next")
    page = await metadata.list_models(ModelListQuery(model_type="embedding"), USER, TENANT)
    assert page.next_cursor == "next" and "secret" not in page.model_dump_json()
    with pytest.raises(ScopeDenied):
        await metadata.list_models(ModelListQuery(model_type="rerank"), USER, TENANT)


def test_management_model_consumers_do_not_load_provider_adapters():
    import ast
    from pathlib import Path

    services = Path(__file__).resolve().parents[3] / "backend/management/services"
    forbidden = (
        "nexent.core.model_service.adapters", "nexent.core.model_service.service", "runtime.model",
    )
    for domain in ("agent/preparation", "tool", "model", "evaluation", "conversation", "knowledge_base/summary",
                   "agent/nl2agent/resource_flow.py", "agent/nl2agent/knowledge_recommendations.py"):
        root = services / domain
        for source in [root] if root.is_file() else root.rglob("*.py"):
            for node in ast.walk(ast.parse(source.read_bytes())):
                if isinstance(node, (ast.ImportFrom, ast.Import)):
                    module = getattr(node, "module", None)
                    for alias in node.names:
                        name = f"{module}.{alias.name}" if module else alias.name
                        assert not name.removeprefix("backend.").startswith(forbidden), (source, name)


@pytest.mark.parametrize("name, named", [("dify_search", True), ("datamate_search", False)])
def test_validation_reranker_uses_versioned_agentos_call(mocker, name, named):
    from management.services.tool import validation
    from infrastructure.rdb import model_bindings

    record = {"model_id": 7, "model_type": "rerank", "update_time": "v1", "api_key": "private"}
    lookup = mocker.patch.object(model_bindings, "find_named_rerank_record", return_value=record if named else None)
    default = mocker.patch.object(model_bindings, "get_bound_model", return_value=record)
    result = [{"index": 1, "relevance_score": 0.9}]
    api = mocker.patch.object(client, "_model_client").return_value
    api.invoke_model = AsyncMock(return_value=SimpleNamespace(output=result))

    class SearchTool:
        def __init__(self, rerank, rerank_model_name, rerank_model):
            self.model = rerank_model

        def forward(self, query):
            return self.model.rerank(query, ["a", "b"], 1)

    mocker.patch.object(validation, "_get_tool_class_by_name", return_value=SearchTool)
    params = {"rerank": True, "rerank_model_name": "repo/name"}
    assert validation._validate_local_tool(name, {"query": "q"}, params, TENANT, USER) == result
    lookup.assert_called_once_with(TENANT, "repo/name")
    assert default.call_count == int(not named)
    payload, user, tenant = api.invoke_model.await_args.args
    assert (user, tenant, payload.operation, payload.model_id, payload.expected_revision) == (USER, TENANT, "rerank", 7, "v1")
    assert payload.input.documents == ["a", "b"] and payload.options.top_n == 1
    assert "private" not in payload.model_dump_json()
