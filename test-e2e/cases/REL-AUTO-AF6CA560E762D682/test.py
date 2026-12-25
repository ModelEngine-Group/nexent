# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Exercise config lifespan reliability without external service side effects."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from dataclasses import replace
import json
import logging
from pathlib import Path
import re
import socket
import subprocess
import sys
import tempfile
import threading
import time
from types import SimpleNamespace

import httpx
import pytest
import pytest_asyncio

from nexent.core.concurrency import LanePolicy, ManagerState, ThreadManager
from nexent.core.concurrency.context import (
    clear_default_thread_manager,
    get_default_thread_manager,
    set_default_thread_manager,
)

try:
    import fcntl  # noqa: F401
except ModuleNotFoundError:  # Branding imports POSIX file locking at module import.
    fcntl = type(sys)('fcntl')
    fcntl.LOCK_SH, fcntl.LOCK_EX, fcntl.LOCK_UN = 1, 2, 8

    def _unavailable_flock(*_args, **_kwargs):
        raise RuntimeError('Branding file locking is unavailable on this platform')

    fcntl.flock = _unavailable_flock
    sys.modules['fcntl'] = fcntl

import contracts.constants.constants as contract_constants
import contracts.constants.environment as env_constants
import infrastructure.rdb.model_records as model_records
import management.api.system.application as config_app
import management.api.northbound.application as northbound_app
import management.services.file.source.recovery as source_recovery
import management.services.knowledge_base.summary.dispatch as summary_dispatch
import management.services.system.recovery as startup_recovery
import management.services.automation.scheduler as automation_scheduler
import management.services.conversation.creator.runtime as creator_runtime
import management.services.evaluation.maintenance as evaluation_maintenance
import management.services.memory.dreaming.scheduler as memory_scheduler
from shared.case_evidence import write_case_evidence


CASE_ID = 'REL-AUTO-AF6CA560E762D682'
SERVICE = 'config-lifespan-reliability-fixture'
SENSITIVE_MARKER = 'synthetic-aidp-credential-not-a-real-key'
pytestmark = [pytest.mark.case_id(CASE_ID), pytest.mark.stage('D5'), pytest.mark.rel]


def _owned_threads():
    return [thread.name for thread in threading.enumerate()
            if thread.name.startswith(f'nexent-{SERVICE}-')]


async def _settle_owned_threads(timeout):
    """Allow executor workers to consume their shutdown sentinel, within budget."""
    deadline = asyncio.get_running_loop().time() + timeout
    while _owned_threads() and asyncio.get_running_loop().time() < deadline:
        await asyncio.sleep(0.01)


def _observe(context):
    snapshot = context.manager.snapshot()
    return {
        'calls': list(context.calls),
        'manager_state': snapshot.state.value,
        'active_count': snapshot.active_count,
        'stuck_count': snapshot.stuck_count,
        'default_is_owned': get_default_thread_manager() is context.manager,
        'owned_threads': _owned_threads(),
        'run_calls': context.run_calls,
        'shutdown_timeouts': list(context.shutdown_timeouts),
        'observations': context.observations,
    }


@pytest_asyncio.fixture
async def lifecycle(monkeypatch, request, caplog):
    """Keep lifecycle/health/manager real and control only side-effect boundaries."""
    previous = get_default_thread_manager()
    manager = ThreadManager(service_name=SERVICE, lane_policies={
        'control-io': LanePolicy(name='control-io', max_workers=1, max_queue_size=2,
                                 shutdown_grace_seconds=2),
        'model-tool-io': LanePolicy(name='model-tool-io', max_workers=1, max_queue_size=2,
                                    shutdown_grace_seconds=2),
    })
    context = SimpleNamespace(manager=manager, calls=[], run_calls=[], shutdown_timeouts=[],
                              observations={}, startup_fault=None)
    caplog.set_level(logging.INFO)
    # northbound_lifespan owns the manager lifecycle; config_lifespan nests inside it.
    monkeypatch.setattr(config_app, 'config_thread_manager', manager)
    monkeypatch.setattr(northbound_app, 'config_thread_manager', manager)
    monkeypatch.setattr(config_app.app.state, 'thread_manager', manager)
    monkeypatch.setattr(config_app, 'ENABLE_AIDP_KNOWLEDGE', False)
    monkeypatch.setattr(config_app, 'AIDP_SERVER_URL', '')
    monkeypatch.setattr(config_app, 'AIDP_API_KEY', '')
    monkeypatch.setattr(env_constants, 'NEXENT_RECOVERY_MODE', 'startup')
    monkeypatch.setattr(env_constants, 'MANAGEMENT_FILE_CLEANSE_ENABLED', False)
    original_start, original_run, original_shutdown = manager.start, manager.run, manager.shutdown
    original_validate = config_app.validate_external_service_configuration

    def start():
        context.calls.append('manager_start')
        return original_start()

    def register(value):
        assert value is manager
        context.calls.append('set_default')
        set_default_thread_manager(value)

    def unregister(value):
        assert value is manager
        context.calls.append('clear_default')
        clear_default_thread_manager(value)

    async def run(lane, spec, function, *args, **kwargs):
        context.run_calls.append((lane, spec.task_name, spec.owner))
        return await original_run(lane, spec, function, *args, **kwargs)

    async def shutdown(timeout=None):
        context.calls.append('manager_shutdown')
        context.shutdown_timeouts.append(timeout)
        return await original_shutdown(timeout=timeout)

    def recover():
        context.calls.append('recover_config_tasks')
        if context.startup_fault == 'recovery':
            raise RuntimeError('controlled recovery failure')
        return {}

    async def upload_cleanup(owner, thread_manager=None):
        assert thread_manager is manager
        context.calls.append('upload_cleanup')
        if context.startup_fault == 'upload':
            raise RuntimeError('controlled upload failure')

    def evaluation_start(value):
        assert value is manager
        context.calls.append('eval_start')

    async def validate():
        context.calls.append('validate_external')
        return await original_validate()

    async def dreaming_start():
        context.calls.append('dreaming_start')

    async def dreaming_stop():
        context.calls.append('dreaming_stop')

    async def start_configuration(run_io):
        context.calls.append('configuration_runtime_start')
        return SimpleNamespace(is_ready=True)

    async def stop_configuration():
        context.calls.append('configuration_runtime_stop')

    def recover_northbound():
        return {}

    async def automation_start(*_args, **_kwargs):
        context.calls.append('automation_start')

    async def automation_stop(*_args, **_kwargs):
        context.calls.append('automation_stop')

    def recover_automation():
        return None

    def recover_model_connectivity():
        # Startup branch of the real model recovery; the write is a DB boundary.
        return 0

    async def source_reconciliation(owner, *, thread_manager=None):
        assert owner in {contract_constants.CONFIG_SERVICE_NAME,
                         contract_constants.NORTHBOUND_SERVICE_NAME}
        assert thread_manager is manager
        context.calls.append('source_reconciliation')
        return asyncio.create_task(asyncio.sleep(0))

    async def review_migrations():
        return None

    @asynccontextmanager
    async def controlled_summary(_app):
        context.calls.append('summary_start')
        try:
            yield
        finally:
            context.calls.append('summary_stop')

    async def shutdown_streams(timeout=None):
        context.calls.append('creator_streams_shutdown')
        context.stream_shutdown_timeouts.append(timeout)

    context.stream_shutdown_timeouts = []
    monkeypatch.setattr(manager, 'start', start)
    monkeypatch.setattr(manager, 'run', run)
    monkeypatch.setattr(manager, 'shutdown', shutdown)
    monkeypatch.setattr(northbound_app, 'set_default_thread_manager', register)
    monkeypatch.setattr(northbound_app, 'clear_default_thread_manager', unregister)
    monkeypatch.setattr(northbound_app, 'start_system_configuration', start_configuration)
    monkeypatch.setattr(northbound_app, 'stop_system_configuration', stop_configuration)
    monkeypatch.setattr(startup_recovery, 'recover_northbound_tasks', recover_northbound)
    monkeypatch.setattr(startup_recovery, 'schedule_interrupted_upload_cleanup', upload_cleanup)
    monkeypatch.setattr(config_app, 'migrate_legacy_outlets', lambda: {'migrated': 0, 'failed': 0})
    monkeypatch.setattr(config_app, 'recover_config_tasks', recover)
    monkeypatch.setattr(config_app, 'start_eval_maintenance', evaluation_start)
    monkeypatch.setattr(config_app, 'validate_external_service_configuration', validate)
    monkeypatch.setattr(evaluation_maintenance, 'stop', lambda: context.calls.append('eval_stop'))
    monkeypatch.setattr(memory_scheduler.dreaming_scheduler, 'start', dreaming_start)
    monkeypatch.setattr(memory_scheduler.dreaming_scheduler, 'stop', dreaming_stop)
    monkeypatch.setattr(automation_scheduler.agent_automation_scheduler, 'start', automation_start)
    monkeypatch.setattr(automation_scheduler.agent_automation_scheduler, 'stop', automation_stop)
    monkeypatch.setattr(automation_scheduler, 'recover_automation_runs', recover_automation)
    monkeypatch.setattr(model_records, 'fail_detecting_models_on_startup', recover_model_connectivity)
    monkeypatch.setattr(source_recovery, 'schedule_source_reconciliation', source_reconciliation)
    monkeypatch.setattr(summary_dispatch, 'summary_lifespan', controlled_summary)
    monkeypatch.setattr(config_app, 'review_pending_migrations', review_migrations)
    monkeypatch.setattr(creator_runtime, 'shutdown_creator_streams', shutdown_streams)
    try:
        yield context
    finally:
        # Observe product ownership before the test's separate safety cleanup.
        product = _observe(context)
        try:
            await original_shutdown(timeout=2)
            await _settle_owned_threads(2)
        finally:
            clear_default_thread_manager(manager)
            if previous is not None:
                set_default_thread_manager(previous)
        cleanup = _observe(context)
        messages = [record.getMessage() for phase in ('setup', 'call')
                    for record in caplog.get_records(phase)]
        evidence_name = re.sub(r'[^A-Za-z0-9_-]', '-', f'{CASE_ID}-{request.node.name}')
        write_case_evidence(evidence_name, {
            'product_before_test_cleanup': product,
            'test_safety_cleanup': cleanup,
            'sensitive_marker_logged': any(SENSITIVE_MARKER in message for message in messages),
        }, secrets=(SENSITIVE_MARKER,))
        assert not _owned_threads(), 'Test safety cleanup left owned worker threads'
        assert get_default_thread_manager() is previous, 'Test polluted the process default manager'
        assert all(SENSITIVE_MARKER not in message for message in messages), 'Credential appeared in logs'


async def _ready(context):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=config_app.app),
                                 base_url='http://test') as client:
        response = await client.get('/health/ready')
    context.observations.setdefault('readiness', []).append({
        'http_status': response.status_code, 'body': response.json(),
    })
    return response


async def _assert_released(context):
    observed = _observe(context)
    context.observations['release_assertion'] = {
        'state': observed['manager_state'], 'default_is_owned': observed['default_is_owned'],
        'active_count': observed['active_count'], 'owned_threads': observed['owned_threads'],
    }
    assert observed['manager_state'] == 'closed', f'Lifecycle did not close manager: {observed}'
    assert observed['active_count'] == 0 and observed['stuck_count'] == 0
    assert not observed['default_is_owned'], 'Lifecycle left the default manager registered'
    await _settle_owned_threads(min(2, config_app.RUNTIME_THREAD_SHUTDOWN_GRACE_SECONDS))
    assert not _owned_threads(), 'Lifecycle left owned worker threads alive beyond its grace budget'


@pytest.mark.asyncio
async def test_startup_order_and_recovery_boundaries(lifecycle):
    async with config_app.config_lifespan(config_app.app):
        expected = ['manager_start', 'set_default', 'configuration_runtime_start',
                    'upload_cleanup', 'source_reconciliation', 'upload_cleanup', 'source_reconciliation',
                    'recover_config_tasks', 'eval_start', 'validate_external', 'dreaming_start',
                    'automation_start', 'summary_start']
        assert lifecycle.calls == expected
        assert lifecycle.run_calls == [
            ('control-io', 'recover-northbound-tasks', 'management.api.northbound.application'),
            ('control-io', 'recover-model-connectivity', 'management.model'),
            ('model-tool-io', 'model-outlet-upgrade', 'sdk'),
            ('control-io', 'recover-config-tasks', 'management.api.system.application'),
            ('control-io', 'recover-automation-runs', 'management.api.system.application'),
        ]
        assert lifecycle.manager.state is ManagerState.RUNNING
        assert get_default_thread_manager() is lifecycle.manager
    await _assert_released(lifecycle)


@pytest.mark.asyncio
@pytest.mark.parametrize('enabled,url,key', [
    (False, '', ''), (True, 'http://aidp-fixture.invalid', SENSITIVE_MARKER),
    (True, '', SENSITIVE_MARKER), (True, 'http://aidp-fixture.invalid', ''),
], ids=['disabled', 'configured', 'missing-url', 'missing-key'])
async def test_external_configuration_validation(lifecycle, monkeypatch, enabled, url, key):
    monkeypatch.setattr(config_app, 'ENABLE_AIDP_KNOWLEDGE', enabled)
    monkeypatch.setattr(config_app, 'AIDP_SERVER_URL', url)
    monkeypatch.setattr(config_app, 'AIDP_API_KEY', key)
    if enabled and (not url or not key):
        with pytest.raises(RuntimeError, match='AIDP_SERVER_URL and AIDP_API_KEY'):
            async with config_app.config_lifespan(config_app.app):
                pytest.fail('Invalid external configuration entered service')
        assert 'dreaming_start' not in lifecycle.calls
    else:
        async with config_app.config_lifespan(config_app.app):
            assert 'dreaming_start' in lifecycle.calls


@pytest.mark.asyncio
async def test_readiness_created_running_stuck_and_closed(lifecycle, monkeypatch):
    before = await _ready(lifecycle)
    assert before.status_code == 503 and before.json()['manager_state'] == 'created'
    async with config_app.config_lifespan(config_app.app):
        running = await _ready(lifecycle)
        assert running.status_code == 200
        assert running.json() == {'status': 'ready', 'manager_state': 'running', 'stuck_count': 0}
        with monkeypatch.context() as fault:
            snapshot = lifecycle.manager.snapshot()
            fault.setattr(lifecycle.manager, 'snapshot', lambda: replace(snapshot, stuck_count=1))
            stuck = await _ready(lifecycle)
            assert stuck.status_code == 503
            assert stuck.json() == {'status': 'not_ready', 'manager_state': 'running', 'stuck_count': 1}
    closed = await _ready(lifecycle)
    assert closed.status_code == 503 and closed.json()['manager_state'] == 'closed'
    await _assert_released(lifecycle)


@pytest.mark.parametrize('fault', ['recovery', 'upload', 'configuration'])
def test_startup_failure_recovers_after_process_restart(tmp_path, fault):
    """Accept an explicit process reset only after a real replacement is ready."""
    probe = Path(__file__).with_name('startup_probe.py')
    processes, logs, event_paths = [], [], {}
    observations = {'fault': fault, 'automatic_recovery_required': False}

    def read_events(path):
        if not path.exists():
            return []
        # A child may still be finishing its latest append.
        lines = path.read_text(encoding='utf-8').splitlines()
        return [json.loads(line) for line in lines if line.endswith('}')]

    def await_probe_start(process, events_path):
        # Heavy product imports are environmental; the 45 s contract budgets
        # measure startup behavior after the probe is ready to serve.
        deadline = time.monotonic() + 120
        while time.monotonic() < deadline:
            if any(item['event'] == 'probe_started' for item in read_events(events_path)):
                return
            assert process.poll() is None, 'Probe process exited during imports'
            time.sleep(0.1)
        pytest.fail('Probe process did not finish imports within 120 seconds')

    def launch(label, *, healthy=False):
        with socket.socket() as listener:
            listener.bind(('127.0.0.1', 0))
            port = listener.getsockname()[1]
        event_path = tmp_path / f'{label}.jsonl'
        event_paths[label] = event_path
        log = tempfile.TemporaryFile(mode='w+t', encoding='utf-8')
        logs.append((label, log))
        command = [sys.executable, str(probe), '--fault', fault,
                   '--events', str(event_path), '--port', str(port)]
        if healthy:
            command.append('--healthy')
        process = subprocess.Popen(command, stdout=log, stderr=subprocess.STDOUT,
                                   creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        processes.append(process)
        return process, event_path, port

    def finish(process):
        forced = process.poll() is None
        if forced:
            process.kill()
        process.wait(timeout=10)
        assert process.poll() is not None, 'Owned process survived forced termination'
        return {'pid': process.pid, 'forced_termination': forced, 'exit_code': process.returncode}

    def health(port):
        try:
            with httpx.Client(timeout=1, trust_env=False) as client:
                response = client.get(f'http://127.0.0.1:{port}/health/ready')
            return {'status': response.status_code, 'body': response.json()}
        except httpx.HTTPError:
            return {'status': None, 'body': None}

    message = {'recovery': 'controlled recovery failure', 'upload': 'controlled upload failure',
               'configuration': 'AIDP_SERVER_URL and AIDP_API_KEY'}[fault]
    try:
        failed, failed_events, failed_port = launch('failed')
        await_probe_start(failed, failed_events)
        deadline = time.monotonic() + 45
        while time.monotonic() < deadline:
            captured = read_events(failed_events)
            if any(item['event'] == 'startup_exception' for item in captured):
                break
            assert failed.poll() is None, f'Child exited without the declared startup fault: {captured}'
            time.sleep(0.1)
        else:
            pytest.fail('Declared startup fault was not observed within 45 seconds')
        error = next(item for item in captured if item['event'] == 'startup_exception')
        assert error['error_type'] == 'RuntimeError' and message in error['message']
        assert not any(item['event'] in ('startup_completed', 'dreaming_start') for item in captured)
        if fault == 'recovery':
            # Upload cleanup belongs to the northbound stage, which completes
            # before config task recovery runs.
            assert any(item['event'] == 'upload_cleanup' for item in captured)
        observations['failed_health'] = health(failed_port)
        assert observations['failed_health']['status'] != 200, 'Failed startup served healthy traffic'
        observations['failed_process'] = finish(failed)
        observations['failed_events'] = read_events(failed_events)

        recovered, recovered_events, recovered_port = launch('recovered', healthy=True)
        assert recovered.pid != failed.pid, 'Recovery reused the failed process'
        await_probe_start(recovered, recovered_events)
        started = time.monotonic()
        while time.monotonic() - started < 45:
            assert recovered.poll() is None, 'Replacement process exited before readiness'
            captured = read_events(recovered_events)
            if any(item['event'] == 'startup_completed' for item in captured):
                status = health(recovered_port)
                if status == {'status': 200, 'body': {'status': 'ready', 'manager_state': 'running',
                                                       'stuck_count': 0}}:
                    break
            time.sleep(0.1)
        else:
            pytest.fail('Replacement process did not become healthy within 45 seconds')
        time.sleep(0.2)
        assert recovered.poll() is None and health(recovered_port) == status
        fresh = next(item for item in captured if item['event'] == 'probe_started')
        assert fresh['fresh_manager_state'] == 'created' and fresh['fresh_default_is_none']
        observations['recovered'] = {'pid': recovered.pid, 'health': status,
                                     'elapsed_seconds': round(time.monotonic() - started, 3),
                                     'events': captured}
    finally:
        try:
            cleanup, cleanup_errors = [], []
            for process in processes:
                try:
                    cleanup.append(finish(process))
                except Exception as error:
                    cleanup_errors.append(f'{process.pid}: {type(error).__name__}: {error}')
            observations['final_process_cleanup'] = cleanup
            assert not cleanup_errors, f'Owned-process cleanup failed: {cleanup_errors}'
        finally:
            observations['all_events'] = {label: read_events(path) for label, path in event_paths.items()}
            for label, log in logs:
                log.seek(0)
                observations[f'{label}_log'] = log.read()
                log.close()
            sensitive_logged = any(SENSITIVE_MARKER in observations[f'{label}_log'] for label, _ in logs)
            observations['sensitive_marker_logged'] = sensitive_logged
            write_case_evidence(f'{CASE_ID}-process-restart-{fault}', observations,
                                secrets=(SENSITIVE_MARKER,))
            assert not sensitive_logged, 'Credential appeared in subprocess logs'


@pytest.mark.asyncio
@pytest.mark.parametrize('body_raises', [False, True], ids=['normal', 'body-error'])
async def test_shutdown_order_and_body_error_propagation(lifecycle, body_raises):
    async def exercise():
        async with config_app.config_lifespan(config_app.app):
            if body_raises:
                raise RuntimeError('controlled request-body failure')

    if body_raises:
        with pytest.raises(RuntimeError, match='controlled request-body failure'):
            await exercise()
    else:
        await exercise()
    assert lifecycle.calls[-5:] == ['dreaming_stop', 'eval_stop', 'configuration_runtime_stop',
                                    'manager_shutdown', 'clear_default']
    assert all(lifecycle.calls.count(name) == 1 for name in lifecycle.calls[-5:])
    assert lifecycle.shutdown_timeouts == [config_app.RUNTIME_THREAD_SHUTDOWN_GRACE_SECONDS]
    assert lifecycle.stream_shutdown_timeouts == [config_app.RUNTIME_THREAD_SHUTDOWN_GRACE_SECONDS]
    await _assert_released(lifecycle)


@pytest.mark.asyncio
async def test_shutdown_error_still_clears_default(lifecycle, monkeypatch):
    original_shutdown = lifecycle.manager.shutdown

    async def failing_shutdown(timeout=None):
        await original_shutdown(timeout=timeout)
        raise RuntimeError('controlled manager shutdown failure')

    monkeypatch.setattr(lifecycle.manager, 'shutdown', failing_shutdown)
    with pytest.raises(RuntimeError, match='controlled manager shutdown failure'):
        async with config_app.config_lifespan(config_app.app):
            pass
    assert lifecycle.calls[-2:] == ['manager_shutdown', 'clear_default']
    await _assert_released(lifecycle)
