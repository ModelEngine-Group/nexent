# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import asyncio
import logging
import time
from contextlib import asynccontextmanager

from backend.http.server.app_factory import create_app
from backend.http.server.thread_capacity import operator_thread_capacity
from runtime.agentos.automation_completion import recover_pending_manual_projections
from runtime.agentos.memory import create_memory_store_router
from runtime.agentos.middleware import AgentOSMiddleware
from runtime.api.agent_stop import router as agent_stop_router
from runtime.api.agent_automation import router as agent_automation_router
from runtime.api.conversation_run import router as conversation_run_router
from runtime.api.creator_ingress import router as creator_ingress_router
from runtime.api.evaluation_trial import router as evaluation_trial_router
from runtime.api.northbound_a2a import router as northbound_a2a_router
from runtime.api.northbound_chat import router as northbound_chat_router
from runtime.agentos.model import create_model_router
from runtime.agentos.model_administration import create_model_administration_router
from runtime.agentos.prepared_run import create_prepared_run_router
from runtime.agentos.resume import create_run_lifecycle_router
from runtime.model.embedding_http import embedding_http_lifespan
from runtime.model.service import ModelService
from runtime.agentos.conversation_projection import recover_pending_turns
from runtime.agentos.first_conversation import recover_first_turns
from runtime.agentos.memory_completion import recover_memory_jobs
from runtime.recovery import recover_streaming_runs, watch_executions
from infrastructure.rdb.model_records import fail_detecting_models_on_startup, get_model_by_model_id
from infrastructure.model_adapter import get_adapter_from_config
from runtime.agentos.debug import stop_agentos_debug as stop_agentos_debug
from runtime.agentos.ephemeral import create_ephemeral_run_router
from runtime.agentos.evaluation import create_evaluation_router
from runtime.agentos.stop_monitor import prepared_run_stops
from runtime.api.voice.streaming import voice_runtime_router as voice_router
from contracts.constants.environment import (
    NEXENT_AGENT_CORE, NEXENT_RECOVERY_MODE, RUNTIME_THREAD_SHUTDOWN_GRACE_SECONDS,
)
from runtime.api.exception_handler import ExceptionHandlerMiddleware
from runtime.api.sandbox import router as sandbox_router
from infrastructure.system_configuration.runtime import (
    start_system_configuration,
    stop_system_configuration,
)
from nexent.core.agents.factory import AgentCoreFactory
from nexent.core.concurrency import (
    ManagedTaskSpec,
    ManagedThreadSpec,
    ManagerState,
    clear_default_thread_manager,
    set_default_thread_manager,
)
from runtime.trajectory import configure_runtime_trajectory
from runtime.thread_management import runtime_thread_manager, shutdown_agent_stream_tasks
from runtime.identity import uses_distributed_runtime
from runtime.sandbox_runtime import configure_runtime_coordination
from runtime.sandbox_proxy_lifecycle import start_sandbox_proxy, stop_sandbox_proxy
from infrastructure.redis.agent_events import journal_follower
from infrastructure.redis.run_state import runtime_state_service

logger = logging.getLogger("runtime_app")


async def _warm_agent_core(core: str) -> None:
    started = time.monotonic()
    try:
        await runtime_thread_manager.run(
            "control-io",
            ManagedTaskSpec(task_name="agent-core-warmup", owner=__name__),
            AgentCoreFactory.warmup,
            core,
        )
    except Exception as error:
        logger.error(
            "event=agent_core_warmup_failed core=%s elapsed_ms=%.1f exception_type=%s",
            core, (time.monotonic() - started) * 1000, type(error).__name__,
        )
        raise
    logger.info("event=agent_core_warmup_completed core=%s elapsed_ms=%.1f", core, (time.monotonic() - started) * 1000)


async def recover_runtime_state():
    from runtime.workspace_cleanup import cleanup_orphaned_agent_workspaces

    await runtime_thread_manager.run(
        "control-io",
        ManagedTaskSpec(
            task_name="recover-runtime-tasks",
            owner="runtime.api.application",
        ),
        recover_streaming_runs,
    )
    cleanup_orphaned_agent_workspaces()


@asynccontextmanager
async def runtime_lifespan(_app):
    # Keep shared HTTP connections available until all Runtime producers drain.
    async with embedding_http_lifespan(), _runtime_services(_app):
        yield


@asynccontextmanager
async def _runtime_services(_app):
    if runtime_thread_manager.state is ManagerState.CREATED:
        runtime_thread_manager.start()
    set_default_thread_manager(runtime_thread_manager)
    runtime_state_service.set_thread_manager(runtime_thread_manager)

    async def run_configuration_io(fn):
        return await runtime_thread_manager.run(
            "control-io",
            ManagedTaskSpec(
                task_name="system-configuration-refresh",
                owner="infrastructure.system_configuration.runtime",
            ),
            fn,
        )

    try:
        configuration_runtime = await start_system_configuration(run_configuration_io)
        if _app is not None:
            _app.state.configuration_runtime = configuration_runtime
        if local_trajectory_processor is not None:
            local_trajectory_processor.start(
                runtime_thread_manager,
                ManagedThreadSpec(
                    task_name="trajectory-file-writer",
                    owner="infrastructure.trace.trajectory_runtime",
                    close_hook=local_trajectory_processor.request_stop,
                ),
            )
        if NEXENT_RECOVERY_MODE == "startup":
            await runtime_thread_manager.run(
                "control-io",
                ManagedTaskSpec(task_name="recover-model-connectivity", owner="runtime"),
                fail_detecting_models_on_startup,
            )
            if not uses_distributed_runtime():
                await recover_runtime_state()
        await runtime_thread_manager.run(
            "control-io",
            ManagedTaskSpec(task_name="sandbox-owner-startup", owner="runtime"),
            configure_runtime_coordination,
            runtime_thread_manager,
            getattr(_app, "state", None),
        )
        async def run_proxy_policy(fn):
            return await runtime_thread_manager.run(
                "sandbox-policy", ManagedTaskSpec(task_name="sandbox-policy-refresh", owner="runtime"), fn,
            )

        async def run_proxy_source(fn):
            return await runtime_thread_manager.run(
                "sandbox-source", ManagedTaskSpec(task_name="sandbox-source-verify", owner="runtime"), fn,
            )

        start_sandbox_proxy(run_proxy_policy, run_source_io=run_proxy_source)
        await _warm_agent_core(NEXENT_AGENT_CORE)
        recovery = asyncio.create_task(recover_pending_turns(), name="prepared-public-turn-recovery")
        first_recovery = asyncio.create_task(recover_first_turns(), name="first-conversation-recovery")
        memory_recovery = asyncio.create_task(recover_memory_jobs(), name="prepared-memory-recovery")
        automation_recovery = asyncio.create_task(recover_pending_manual_projections(), name="manual-automation-recovery")
        reconciler = asyncio.create_task(watch_executions(runtime_thread_manager))
        try:
            yield
        finally:
            recovery.cancel()
            first_recovery.cancel()
            memory_recovery.cancel()
            automation_recovery.cancel()
            reconciler.cancel()
            await asyncio.gather(recovery, first_recovery, memory_recovery, automation_recovery, reconciler, return_exceptions=True)
    finally:
        shutdown_deadline = time.monotonic() + RUNTIME_THREAD_SHUTDOWN_GRACE_SECONDS

        try:
            pending_stream_tasks = await shutdown_agent_stream_tasks(timeout=max(0, shutdown_deadline - time.monotonic()))
            if pending_stream_tasks:
                logger.warning(
                    "Agent stream tasks exceeded shutdown grace pending=%s",
                    pending_stream_tasks,
                )
        finally:
            try:
                from nexent.core.agents.sandbox.execution import SandboxPoolManager

                sandbox_pool = SandboxPoolManager._instance
                if sandbox_pool is not None:
                    await runtime_thread_manager.run(
                        "control-io",
                        ManagedTaskSpec(task_name="sandbox-pool-shutdown", owner="runtime"),
                        sandbox_pool.shutdown,
                        logger,
                    )
            finally:
                try:
                    if local_trajectory_processor is not None:
                        local_trajectory_processor.request_stop()
                        await runtime_thread_manager.run(
                            "control-io",
                            ManagedTaskSpec("trajectory-file-shutdown", "runtime.api.application"),
                            local_trajectory_processor.shutdown,
                        )
                finally:
                    try:
                        try:
                            await stop_sandbox_proxy()
                        finally:
                            await stop_system_configuration()
                    finally:
                        try:
                            try:
                                await prepared_run_stops.close()
                            finally:
                                await journal_follower.close()
                        finally:
                            try:
                                await runtime_thread_manager.shutdown(timeout=max(0, shutdown_deadline - time.monotonic()))
                            finally:
                                clear_default_thread_manager(runtime_thread_manager)


local_trajectory_processor = configure_runtime_trajectory()

app = create_app(
    title="Nexent Runtime API",
    description="Runtime APIs",
    lifespan=runtime_lifespan,
    gateway_identity_audience="runtime",
)
if hasattr(app, "state"):
    app.state.thread_manager = runtime_thread_manager


@app.get("/internal/thread-capacity", include_in_schema=False)
async def thread_capacity():
    """Return the Runtime process-local thread capacity snapshot."""
    return runtime_thread_manager.snapshot()


@app.get("/ops/v1/thread-capacity/runtime")
async def runtime_capacity_for_operator():
    return operator_thread_capacity(runtime_thread_manager)


app.add_middleware(ExceptionHandlerMiddleware)
app.add_middleware(AgentOSMiddleware)

app.include_router(create_model_router(ModelService(get_model_by_model_id, get_adapter_from_config)))
app.include_router(create_memory_store_router())
app.include_router(create_model_administration_router())
app.include_router(create_evaluation_router())
app.include_router(create_run_lifecycle_router())
app.include_router(agent_stop_router)
app.include_router(conversation_run_router)
app.include_router(creator_ingress_router)
app.include_router(agent_automation_router)
app.include_router(evaluation_trial_router)
app.include_router(northbound_chat_router)
app.include_router(northbound_a2a_router)
app.include_router(create_prepared_run_router())
app.include_router(create_ephemeral_run_router())
app.include_router(voice_router)
app.include_router(sandbox_router)
