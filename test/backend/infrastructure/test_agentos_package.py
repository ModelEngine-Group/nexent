# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Check that AgentOS works without either service on the import path."""

import ast
from pathlib import Path
import sys

import pytest

ROOT = Path(__file__).resolve().parents[3]
PACKAGE = ROOT / "backend/nexent_agentos"


def test_protocol_has_no_host_or_storage_dependency():
    from nexent_agentos import client, server, protocol, identity

    assert client.AgentOSClient and server.AgentOSMiddleware and identity.ServicePrincipal
    assert set(protocol.OPERATIONS_BY_PATH).isdisjoint(protocol.MANAGEMENT_OPERATION_PATHS)
    allowed = sys.stdlib_module_names | {"pydantic", "fastapi", "starlette", "httpx", "jwt", "nexent_agentos"}
    for path in PACKAGE.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Import):
                assert all(item.name.split(".")[0] in allowed for item in node.names), path
            elif isinstance(node, ast.ImportFrom) and not node.level:
                assert node.module.split(".")[0] in allowed, (path, node.module)


def test_legacy_imports_share_wire_types():
    from contracts.agentos import PreparedAgentRun
    from contracts.agentos_knowledge import KnowledgeOperation
    from contracts.errors.exceptions import RuntimeUpstreamError
    from nexent_agentos import protocol, errors, knowledge

    assert PreparedAgentRun is protocol.PreparedAgentRun
    assert KnowledgeOperation is knowledge.KnowledgeOperation
    assert RuntimeUpstreamError is errors.RuntimeUpstreamError


def test_service_implementations_never_import_the_peer():
    for host, peer in (("runtime", "management"), ("management", "runtime")):
        for path in (ROOT / "backend" / host).rglob("*.py"):
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8-sig"))):
                if not isinstance(node, (ast.ImportFrom, ast.Import)):
                    continue
                module = getattr(node, "module", None)
                for item in node.names:
                    name = f"{module}.{item.name}" if module else item.name
                    assert name.removeprefix("backend.").split(".")[0] != peer, (path, name)


def test_all_contract_consumers_ship_protocol_package():
    for image in ("main", "ops"):
        dockerfile = ROOT / "deploy/images/dockerfiles" / image / "Dockerfile"
        assert "COPY backend/nexent_agentos /opt/backend/nexent_agentos" in dockerfile.read_text(encoding="utf-8")


@pytest.mark.parametrize("method,path", [("GET", None), ("POST", "/api/unrelated")])
async def test_signed_callback_is_bound_to_post_and_its_declared_path(method, path):
    from fastapi import HTTPException, Request
    from nexent_agentos.callbacks import read_agentos_callback
    from nexent_agentos.identity import ServicePrincipal, sign_call
    from nexent_agentos.protocol import CreatorRunStop, ManagementOperation

    secret = "agentos-package-test-key-not-for-production"
    operation = ManagementOperation.CREATOR_RUN_STOP
    body = CreatorRunStop(conversation_id=41).model_dump_json().encode()
    token = sign_call(operation, body, ServicePrincipal("user", "tenant"), secret=secret)
    request = Request({
        "type": "http", "path": path or operation.value, "query_string": b"", "method": method,
        "headers": [(b"authorization", b"Bearer " + token.encode())],
    })
    with pytest.raises(HTTPException) as denied:
        await read_agentos_callback(request, operation, CreatorRunStop, secret=secret)
    assert denied.value.status_code == 400
    assert denied.value.detail == {"code": "AGENTOS_INVALID_REQUEST"}
