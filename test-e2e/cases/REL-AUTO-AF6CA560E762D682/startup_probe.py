# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Run an owned Config process with controlled persistence and real threads."""

from __future__ import annotations

import argparse
import asyncio
from contextlib import asynccontextmanager, contextmanager
import json
import os
from pathlib import Path
import sys
import threading
import time
from types import SimpleNamespace


try:
    import fcntl  # noqa: F401
except ModuleNotFoundError:  # Branding imports POSIX file locking at module import.
    fcntl = type(sys)('fcntl')
    fcntl.LOCK_SH, fcntl.LOCK_EX, fcntl.LOCK_UN = 1, 2, 8

    def _unavailable_flock(*_args, **_kwargs):
        raise RuntimeError('Branding file locking is unavailable on this platform')

    fcntl.flock = _unavailable_flock
    sys.modules['fcntl'] = fcntl


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--fault', choices=('recovery', 'upload', 'configuration'), required=True)
    parser.add_argument('--healthy', action='store_true')
    parser.add_argument('--events', type=Path, required=True)
    parser.add_argument('--port', type=int, required=True)
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[3]
    for source in (root, root / 'backend', root / 'sdk'):
        sys.path.insert(0, str(source))
    os.environ.setdefault('NEXENT_RECOVERY_MODE', 'startup')

    import uvicorn
    from contracts.constants.constants import CONFIG_SERVICE_NAME
    import contracts.constants.environment as env_constants
    import infrastructure.rdb.model_records as model_records
    import management.api.system.application as config_app
    import management.api.northbound.application as northbound_app
    import management.services.file.source.recovery as source_recovery
    import management.services.knowledge_base.summary.dispatch as summary_dispatch
    import management.services.system.recovery as recovery
    import management.services.automation.scheduler as automation_scheduler
    import management.services.conversation.creator.runtime as creator_runtime
    import management.services.evaluation.maintenance as maintenance
    import management.services.memory.dreaming.scheduler as memory
    from nexent.core.concurrency.context import get_default_thread_manager

    env_constants.NEXENT_RECOVERY_MODE = 'startup'
    env_constants.MANAGEMENT_FILE_CLEANSE_ENABLED = False

    def emit(event, **fields):
        record = {'event': event, 'pid': os.getpid(), 'time': time.time(), **fields}
        with args.events.open('a', encoding='utf-8') as output:
            output.write(json.dumps(record) + '\n')

    def recover():
        emit('recover_config_tasks')
        if not args.healthy and args.fault == 'recovery':
            raise RuntimeError('controlled recovery failure')
        return {}

    async def upload_cleanup(owner, thread_manager=None):
        emit('upload_cleanup', owner=owner)
        if not args.healthy and args.fault == 'upload' and owner == CONFIG_SERVICE_NAME:
            raise RuntimeError('controlled upload failure')

    async def dreaming_start():
        emit('dreaming_start')

    async def dreaming_stop():
        emit('dreaming_stop')

    async def start_configuration(run_io):
        return SimpleNamespace(is_ready=True)

    async def stop_configuration():
        return None

    def recover_northbound():
        return {}

    async def automation_start(*_args, **_kwargs):
        return None

    async def automation_stop(*_args, **_kwargs):
        return None

    def recover_automation():
        return None

    def recover_model_connectivity():
        return 0

    async def source_reconciliation(owner, *, thread_manager=None):
        return asyncio.create_task(asyncio.sleep(0))

    async def review_migrations():
        return None

    @asynccontextmanager
    async def controlled_summary(_app):
        emit('summary_start')
        try:
            yield
        finally:
            emit('summary_stop')

    async def shutdown_streams(timeout=None):
        return None

    # Application binds recover_config_tasks directly; northbound recovery and
    # upload cleanup resolve through management.services.system.recovery at call time.
    config_app.recover_config_tasks = recover
    recovery.recover_northbound_tasks = recover_northbound
    recovery.schedule_interrupted_upload_cleanup = upload_cleanup
    source_recovery.schedule_source_reconciliation = source_reconciliation
    model_records.fail_detecting_models_on_startup = recover_model_connectivity
    summary_dispatch.summary_lifespan = controlled_summary
    config_app.review_pending_migrations = review_migrations
    config_app.migrate_legacy_outlets = lambda: {'migrated': 0, 'failed': 0}
    northbound_app.start_system_configuration = start_configuration
    northbound_app.stop_system_configuration = stop_configuration
    automation_scheduler.agent_automation_scheduler.start = automation_start
    automation_scheduler.agent_automation_scheduler.stop = automation_stop
    automation_scheduler.recover_automation_runs = recover_automation
    creator_runtime.shutdown_creator_streams = shutdown_streams
    config_app.ENABLE_AIDP_KNOWLEDGE = not args.healthy and args.fault == 'configuration'
    config_app.AIDP_SERVER_URL = ''
    config_app.AIDP_API_KEY = ''
    memory.dreaming_scheduler.start = dreaming_start
    memory.dreaming_scheduler.stop = dreaming_stop

    # Retain the real long-lived maintenance loop without any database access,
    # even if a slow test exceeds one maintenance interval.
    maintenance.list_dispatchable_pending_runs = lambda: []

    class EmptyTenantSession:
        def query(self, *_args):
            return self

        def distinct(self):
            return self

        def all(self):
            return []

    @contextmanager
    def controlled_session():
        yield EmptyTenantSession()

    maintenance.get_db_session = controlled_session
    original_lifespan = config_app.app.router.lifespan_context

    @asynccontextmanager
    async def observed_lifespan(app):
        try:
            async with original_lifespan(app):
                emit('startup_completed')
                yield
        except BaseException as error:
            emit('startup_exception', error_type=type(error).__name__, message=str(error))
            raise
        finally:
            emit('lifespan_returned', manager_state=config_app.config_thread_manager.state.value,
                 default_is_owned=get_default_thread_manager() is config_app.config_thread_manager,
                 maintenance_running=maintenance._running,
                 threads=[{'name': item.name, 'daemon': item.daemon} for item in threading.enumerate()])

    config_app.app.router.lifespan_context = observed_lifespan
    emit('probe_started', fresh_manager_state=config_app.config_thread_manager.state.value,
         fresh_default_is_none=get_default_thread_manager() is None)
    uvicorn.run(config_app.app, host='127.0.0.1', port=args.port, log_level='warning')


if __name__ == '__main__':
    main()
