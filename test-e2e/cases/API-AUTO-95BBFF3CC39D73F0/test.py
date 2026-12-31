# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

from __future__ import annotations

import time
from contextlib import AsyncExitStack
from secrets import token_hex

import httpx
import jwt
import pytest

from contracts.constants import environment
from gateway.application import create_gateway_app
from gateway.utils.configuration import GatewaySettings
from permission.identity.downstream import IDENTITY_HEADER, sign_identity
from nexent.core.concurrency import ThreadManager
from shared.http import assert_status, client

RUNTIME_LANES = {
    "agent-run",
    "data-process",
    "sandbox-policy",
    "sandbox-source",
    "control-io",
    "run-finalization",
    "memory-write",
    "memory-read",
    "model-tool-io",
    "model-embedding",
    "automation-proposal",
    "creator-tool",
    "mcp-session",
    "sandbox",
    "background-service",
    "evaluation",
    "evaluation-judge",
}

CONFIG_LANES = {
    "file-stream",
    "file-upload",
    "office-conversion",
    "data-process",
    "control-io",
    "background-service",
    "dreaming",
    "dreaming-model-io",
    "evaluation",
    "evaluation-heartbeat",
    "memory-read",
    "memory-write",
    "model-tool-io",
}


def _lane_names(snapshot: dict) -> set[str]:
    lanes = snapshot.get("lanes")
    if isinstance(lanes, dict):
        return {str(name) for name in lanes.keys()}
    if isinstance(lanes, list):
        names: set[str] = set()
        for entry in lanes:
            if isinstance(entry, dict):
                name = entry.get("name") or entry.get("lane") or entry.get("lane_name")
                if name is not None:
                    names.add(str(name))
        return names
    return set()


def _normalized_state(snapshot: dict) -> str:
    state = snapshot.get("state")
    if isinstance(state, dict):
        state = state.get("value")
    value = str(state)
    return value.lower()


async def _probe(app, audience: str):
    identity = {"user_id": "capacity-probe", "tenant_id": "capacity-fixture", "kind": "session"}
    path = "/internal/thread-capacity"

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as api:
        assert_status(await api.get(path), 401)

        async def read_internal(route: str):
            token = sign_identity(identity, audience, "GET", route, b"")
            response = await api.get(route, headers={IDENTITY_HEADER: token})
            assert_status(response, 200)
            return response.json()

        snapshot = await read_internal(path)
        assert path not in (await read_internal("/openapi.json"))["paths"]
        return snapshot


async def _probe_public_gateway(apps):
    settings = GatewaySettings(
        runtime_url="http://runtime", management_url="http://management",
        jwt_issuer=environment.JWT_ISSUER, jwt_secret=environment.JWT_SECRET,
        signing_secret=environment.GATEWAY_SIGNING_SECRET,
    )

    async def lookup(query):
        user_id = query["user_id"]
        return {"kind": "session", "user_id": user_id, "tenant_id": "fixture",
                "roles": ["SU" if user_id == "operator" else "USER"]}

    def session(user_id):
        now = int(time.time())
        token = jwt.encode({"sub": user_id, "ver": 1, "aud": "authenticated",
                            "iss": settings.jwt_issuer, "iat": now, "exp": now + 60},
                           settings.jwt_secret, algorithm="HS256")
        return {"Authorization": f"Bearer {token}"}

    async with AsyncExitStack() as stack:
        upstreams = {
            service: await stack.enter_async_context(httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url=f"http://{service}",
            ))
            for service, app in apps.items()
        }

        async def forward(request):
            return await upstreams[request.url.host].send(request, stream=True)

        gateway = create_gateway_app(
            settings=settings, identity_lookup=lookup, transport=httpx.MockTransport(forward),
        )
        await stack.enter_async_context(gateway.router.lifespan_context(gateway))
        edge = await stack.enter_async_context(httpx.AsyncClient(
            transport=httpx.ASGITransport(app=gateway), base_url="http://gateway",
        ))
        for service, expected_name in (("runtime", "runtime"), ("management", "config")):
            path = f"/api/ops/v1/thread-capacity/{service}"
            response = await edge.get(path, headers=session("operator"))
            assert_status(response, 200)
            assert response.json()["service_name"] == expected_name
            assert "control-io" in _lane_names(response.json())
            assert response.headers["cache-control"] == "no-store"
            assert_status(await edge.get(path, headers={IDENTITY_HEADER: "forged"}), 401)
            assert_status(await edge.get(path, headers=session("reader")), 403)
            assert_status(await edge.post(path, headers=session("operator")), 404)
        assert_status(await edge.get("/internal/thread-capacity", headers=session("operator")), 404)


@pytest.mark.stage("D2")
@pytest.mark.case_id("API-AUTO-95BBFF3CC39D73F0")
@pytest.mark.asyncio
async def test_thread_capacity_returns_process_local_snapshot_and_stays_out_of_openapi(monkeypatch):
    # This probe checks a route and a process-local manager, without a file archive.
    monkeypatch.setattr("runtime.execution.trajectory.configure_runtime_trajectory", lambda: None)
    from management.api.system import application as config
    from runtime.api import application as runtime

    # Use synthetic signing keys in isolated ASGI apps. The deployed Gateway is
    # probed separately and its signing configuration is never read.
    monkeypatch.setattr(environment, "JWT_SECRET", token_hex(32))
    monkeypatch.setattr(environment, "GATEWAY_SIGNING_SECRET", token_hex(32))
    monkeypatch.setattr(environment, "GATEWAY_AUTH_ENABLED", True)
    runtime_manager = ThreadManager("runtime", runtime.runtime_thread_manager._policies)
    config_manager = ThreadManager("config", config.config_thread_manager._policies)
    monkeypatch.setattr(runtime, "runtime_thread_manager", runtime_manager)
    monkeypatch.setattr(config, "config_thread_manager", config_manager)
    for app in (runtime.app, config.app):
        monkeypatch.setattr(app, "middleware_stack", None)

    async with AsyncExitStack() as stack:
        for manager in (runtime_manager, config_manager):
            manager.start()
            stack.push_async_callback(manager.shutdown, timeout=5)
        runtime_snapshot = await _probe(runtime.app, "runtime")
        config_snapshot = await _probe(config.app, "management")
        await _probe_public_gateway({"runtime": runtime.app, "management": config.app})
    async with client("config") as gateway:
        assert_status(await gateway.get("/internal/thread-capacity"), 404)

    for service, snapshot, expected_lanes in (
        ("runtime", runtime_snapshot, RUNTIME_LANES),
        ("config", config_snapshot, CONFIG_LANES),
    ):
        assert _normalized_state(snapshot) == "running", (
            f"{service} snapshot state={snapshot.get('state')!r}, expected running"
        )
        stuck = snapshot.get("stuck_count")
        assert isinstance(stuck, int) and stuck >= 0, (
            f"{service} snapshot stuck_count must be a non-negative int, got {stuck!r}"
        )
        lanes = _lane_names(snapshot)
        assert lanes == expected_lanes, (
            f"{service} snapshot lanes={sorted(lanes)} != expected {sorted(expected_lanes)}"
        )
        control = next(lane for lane in snapshot["lanes"] if lane["name"] == "control-io")
        assert control["capacity"] == control["max_workers"] + control["max_queue_size"]
        assert control["available_count"] == control["capacity"]

    assert _lane_names(runtime_snapshot) != _lane_names(config_snapshot), (
        "runtime and config snapshots must not expose identical lane topology"
    )

    for service, snapshot in (("runtime", runtime_snapshot), ("config", config_snapshot)):
        service_name = snapshot.get("service_name")
        assert service_name == service, (
            f"{service} snapshot service_name={service_name!r}, expected {service!r}"
        )
