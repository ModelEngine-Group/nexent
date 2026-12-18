# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Compose operations APIs while preserving minimal health startup."""

from fastapi import FastAPI

from contracts.constants.environment import APP_VERSION, OPS_MONITORING_ENABLED
from web.server.exception_handlers import register_exception_handlers
from permission.identity.middleware import GatewayIdentityMiddleware
from permission.operations.routes import router as access_router
from ops.api.system.health import router as health_router
from ops.api.system.configuration import router as system_configuration_router
from ops.lifecycle.lifespan import ops_lifespan, trajectory_enabled


def create_app() -> FastAPI:
    """Create an operations application and its process-local state."""
    application = FastAPI(
        title="Nexent Operations API",
        version=APP_VERSION,
        lifespan=ops_lifespan,
        root_path="/api",
    )
    application.state.ready = False
    register_exception_handlers(application)
    application.include_router(access_router)
    application.include_router(health_router)
    application.add_middleware(GatewayIdentityMiddleware, audience="ops")
    # Outermost: /nb responses leave this process in the published partner envelope.
    from ops.api.northbound.envelope import NorthboundEnvelopeMiddleware

    application.add_middleware(NorthboundEnvelopeMiddleware)
    application.include_router(system_configuration_router)
    if trajectory_enabled():
        from ops.api.trajectory.routes import router as trajectory_router
        from ops.api.trajectory.directory import router as directory_router

        application.include_router(trajectory_router)
        application.include_router(directory_router)
    else:
        from ops.api.trajectory.routes import imports_router

        application.include_router(imports_router, prefix="/trajectory")
    if OPS_MONITORING_ENABLED:
        from ops.api.monitoring.routes import ops_router

        application.include_router(ops_router)
        # Northbound gates: hand-written /nb/v1/monitoring routes over the
        # same handlers, identity dependency and selection contracts; the
        # envelope middleware wraps their responses into the partner
        # contract. Declared via @nb_exposed and registered in the gateway
        # exposure snapshot by the offline generator.
        from ops.api.northbound_gates import nb_capability_routers

        for gate_router in nb_capability_routers():
            application.include_router(gate_router)
    return application


app = create_app()
