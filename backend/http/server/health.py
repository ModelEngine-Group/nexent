# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Process-local liveness and readiness endpoints."""

from fastapi import FastAPI, Response, status


def install_health_contract(app: FastAPI) -> None:
    """Install dependency-free process health endpoints."""

    @app.get("/health/live", include_in_schema=False)
    async def health_live() -> dict[str, str]:
        return {"status": "alive"}

    @app.get("/health/ready", include_in_schema=False)
    async def health_ready(response: Response) -> dict[str, str | int | bool]:
        if any(task.done() for task in getattr(app.state, "required_background_tasks", ())):
            response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
            return {"status": "not_ready", "background_state": "stopped"}
        configuration = getattr(app.state, "configuration_runtime", None)
        if configuration is not None and not configuration.is_ready:
            response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
            return {
                "status": "not_ready",
                "configuration_ready": False,
            }
        coordinator = getattr(app.state, "sandbox_coordinator", None)
        if coordinator is not None and coordinator.lost_coordination.is_set():
            response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
            return {"status": "not_ready", "reason": "coordination_unknown"}
        manager = getattr(app.state, "thread_manager", None)
        if manager is None:
            return {"status": "ready"}

        snapshot = manager.snapshot()
        manager_state = getattr(snapshot.state, "value", str(snapshot.state))
        if manager_state != "running" or snapshot.stuck_count > 0:
            response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
            return {
                "status": "not_ready",
                "manager_state": manager_state,
                "stuck_count": snapshot.stuck_count,
            }
        return {
            "status": "ready",
            "manager_state": manager_state,
            "stuck_count": 0,
        }
