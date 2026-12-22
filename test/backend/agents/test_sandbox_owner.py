# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

from contextlib import nullcontext
from dataclasses import replace
from unittest.mock import Mock

import pytest

from nexent.core.agents.sandbox_contracts import SandboxOwner, SystemSandboxProfile
from runtime.sandbox_journal import SandboxCoordinationUnknown, SandboxRunJournal
from runtime.sandbox_owner import SandboxOwnerFacts, SandboxOwnerObserver


@pytest.fixture
def facts(tmp_path):
    owner = SandboxOwner('release', 'namespace', 'runtime', 'uid', '10.0.0.1', 'epoch-old')
    store = SandboxOwnerFacts(SandboxRunJournal(tmp_path), owner)
    process = {'pid': 123, 'start_ticks': '100', 'boot_id': 'boot-a', 'container_id': 'container-a',
               'container_name': 'nexent-runtime'}
    store.initialize(process)
    return store, owner, process


def test_resource_intent_precedes_observation_and_generation_is_immutable(facts):
    store, owner, _ = facts
    assert store.read(owner.epoch)['resource_state'] == 'NOT_CREATED'
    with pytest.raises(SandboxCoordinationUnknown):
        store.observe_pod(owner, 'pod-a', 'container-a', ready=True)
    store.creation_intent(owner, SystemSandboxProfile('image:tag', 'claim'), 'sandbox-name')
    assert store.read(owner.epoch)['resource_state'] == 'CREATING'
    store.observe_pod(owner, 'pod-a')
    assert store.read(owner.epoch)['resource_state'] == 'BOUND'
    store.observe_pod(owner, 'pod-a', 'container-a', ready=True)
    assert store.read(owner.epoch)['resource_state'] == 'READY'
    with pytest.raises(SandboxCoordinationUnknown):
        store.observe_pod(owner, 'pod-b', 'container-a', ready=True)
    with pytest.raises(SandboxCoordinationUnknown):
        store.observe_pod(owner, 'pod-a', 'container-b', ready=True)


def test_retirement_requires_exact_uid_and_prevents_same_epoch_recreation(facts):
    store, owner, _ = facts
    profile = SystemSandboxProfile('image:tag', 'claim')
    store.creation_intent(owner, profile, 'sandbox-name')
    store.observe_pod(owner, 'pod-a', 'container-a', ready=True)
    with pytest.raises(SandboxCoordinationUnknown):
        store.terminated(owner, 'foreign')
    store.terminated(owner, 'pod-a')
    with pytest.raises(SandboxCoordinationUnknown):
        store.creation_intent(owner, profile, 'sandbox-name')


def test_owner_initialization_is_idempotent_and_cannot_reset_ready_facts(facts):
    store, owner, process = facts
    store.creation_intent(owner, SystemSandboxProfile('image:tag', 'claim'), 'sandbox-name')
    store.initialize(process)
    assert store.read(owner.epoch)['resource_state'] == 'CREATING'
    with pytest.raises(SandboxCoordinationUnknown):
        store.initialize({**process, 'start_ticks': '200'})


@pytest.mark.parametrize('mutation', [
    {'updated_at': float('nan')}, {'resource_state': 'READY'}, {'pod_uid': 'undeclared'},
])
def test_corrupt_owner_facts_cannot_supply_termination_or_fallback_authority(facts, mutation):
    store, owner, _ = facts
    fact = store.read(owner.epoch)
    fact.update(mutation)
    with pytest.raises(SandboxCoordinationUnknown):
        store.validate(fact)


@pytest.mark.parametrize('ticks,stopped', [('100', False), ('200', True), (FileNotFoundError(), True)])
def test_epoch_change_alone_does_not_prove_process_death(facts, mocker, ticks, stopped):
    store, owner, process = facts
    api = Mock()
    observer = SandboxOwnerObserver(lambda: nullcontext(api), replace(owner, epoch='epoch-new'), process)
    lookup = mocker.patch('runtime.sandbox_owner.process_start_ticks')
    if isinstance(ticks, Exception):
        lookup.side_effect = ticks
    else:
        lookup.return_value = ticks
    assert observer.process_stopped(store.read(owner.epoch)) is stopped
    api.read_namespaced_pod.assert_not_called()


@pytest.mark.parametrize('condition,stopped', [('404', False), ('replacement-uid', False),
                                              ('phase-failed', False), ('wrong-container', False),
                                              ('terminated', True), ('last-terminated', True)])
def test_only_exact_terminated_container_facts_prove_remote_owner_death(facts, condition, stopped):
    store, owner, process = facts
    api = Mock()
    observer = SandboxOwnerObserver(lambda: nullcontext(api), replace(owner, pod_uid='current-uid'), process)
    pod = {'metadata': {'uid': owner.pod_uid}, 'status': {'phase': 'Failed', 'containerStatuses': []}}
    if condition == '404':
        api.read_namespaced_pod.side_effect = RuntimeError('404')
    else:
        if condition == 'replacement-uid':
            pod['metadata']['uid'] = 'replacement'
        if condition in ('wrong-container', 'terminated', 'last-terminated'):
            state_key = 'lastState' if condition == 'last-terminated' else 'state'
            pod['status']['containerStatuses'] = [{
                'name': 'nexent-runtime', state_key: {'terminated': {
                    'containerID': 'foreign' if condition == 'wrong-container' else process['container_id'],
                    'finishedAt': 'time',
                }},
            }]
        api.read_namespaced_pod.return_value = pod
    assert observer.process_stopped(store.read(owner.epoch)) is stopped


@pytest.mark.parametrize('condition,stopped', [
    ('no-history', True), ('new-linux-boot', True), ('equal-ticks', False), ('earlier-ticks', False),
    ('different-deployment', False), ('different-pod', False), ('different-pod-name', False),
    ('different-namespace', False),
    ('deleting-pod', False), ('host-pid', False), ('shared-pid', False), ('old-not-init', False),
    ('current-not-init', False), ('stale-status', False), ('waiting', False), ('missing-started-at', False),
    ('other-container', False), ('not-a-regular-container', False), ('duplicate-status', False),
])
def test_pid1_replacement_requires_a_verified_current_container(facts, condition, stopped):
    store, owner, process = facts
    fact = store.read(owner.epoch)
    old = fact['process'] = {**process, 'pid': 1}
    current = {**old, 'container_id': 'container-b', 'start_ticks': '200'}
    current_owner = replace(owner, epoch='new')
    status = {'name': old['container_name'], 'containerID': current['container_id'],
              'state': {'running': {'startedAt': '2026-11-23T01:00:00Z'}}}
    metadata = {'name': owner.pod_name, 'namespace': owner.namespace, 'uid': owner.pod_uid}
    spec = {'containers': [{'name': old['container_name']}]}
    pod = {'metadata': metadata, 'spec': spec, 'status': {'containerStatuses': [status]}}

    if condition == 'new-linux-boot':
        current.update(boot_id='boot-b', start_ticks='42')
    elif condition in ('equal-ticks', 'earlier-ticks'):
        current['start_ticks'] = '100' if condition == 'equal-ticks' else '99'
    elif condition == 'different-deployment':
        current_owner = replace(current_owner, deployment_id='foreign')
    elif condition == 'different-pod':
        current_owner = replace(current_owner, pod_uid='foreign')
    elif condition == 'different-pod-name':
        metadata['name'] = 'foreign'
    elif condition == 'different-namespace':
        metadata['namespace'] = 'foreign'
    elif condition == 'deleting-pod':
        metadata['deletionTimestamp'] = '2026-11-23T01:00:00Z'
    elif condition == 'host-pid':
        spec['hostPID'] = True
    elif condition == 'shared-pid':
        spec['shareProcessNamespace'] = True
    elif condition == 'old-not-init':
        old['pid'] = 123
    elif condition == 'current-not-init':
        current['pid'] = 123
    elif condition == 'stale-status':
        status['containerID'] = 'intermediate-container'
    elif condition == 'waiting':
        status['state'] = {'waiting': {'reason': 'ContainerCreating'}}
    elif condition == 'missing-started-at':
        status['state']['running'] = {}
    elif condition == 'other-container':
        current['container_name'] = 'sidecar'
    elif condition == 'not-a-regular-container':
        spec['initContainers'] = spec.pop('containers')
    elif condition == 'duplicate-status':
        pod['status']['containerStatuses'].append(status.copy())

    api = Mock()
    api.read_namespaced_pod.return_value = pod
    observer = SandboxOwnerObserver(lambda: nullcontext(api), current_owner, current)
    assert observer.process_stopped(fact) is stopped


@pytest.mark.parametrize('mutation', [
    {'version': 2}, {'process_stopped_at': -1}, {'process': {}},
    {'resource_state': 'OTHER'}, {'profile': ''},
    {'resource_state': 'CREATING'},
    {'resource_state': 'BOUND', 'pod_name': 'sandbox', 'profile': 'digest'},
    {'resource_state': 'READY', 'pod_name': 'sandbox', 'profile': 'digest', 'pod_uid': 'uid'},
])
def test_invalid_owner_evidence_cannot_enable_execution(facts, mutation):
    store, owner, _ = facts
    fact = store.read(owner.epoch)
    fact.update(mutation)
    with pytest.raises(SandboxCoordinationUnknown):
        SandboxOwnerFacts.validate(fact)


def test_owner_and_resource_events_require_the_exact_epoch(facts):
    store, owner, process = facts
    assert store.permits_pre_execution_fallback(owner)
    with pytest.raises(SandboxCoordinationUnknown, match='another Runtime'):
        store.permits_pre_execution_fallback(replace(owner, epoch='foreign'))
    store.missing(owner, 'service')
    store.missing(owner, 'pod')
    store.creation_intent(owner, SystemSandboxProfile('image:tag', 'claim'), 'sandbox')
    assert not store.permits_pre_execution_fallback(owner)
    with pytest.raises(SandboxCoordinationUnknown, match='immutable'):
        store.creation_intent(owner, SystemSandboxProfile('image:other', 'claim'), 'sandbox')
    with pytest.raises(ValueError, match='concrete container'):
        store.observe_pod(owner, 'pod', ready=True)
    with pytest.raises(SandboxCoordinationUnknown, match='does not prove'):
        store.missing(owner, 'pod')
    store.record_process_stopped()
    store.record_process_stopped()
    with pytest.raises(SandboxCoordinationUnknown, match='cannot restart'):
        store.initialize(process)


def test_missing_owner_fact_cannot_authorize_mutation_and_mismatch_cannot_be_read(facts):
    store, owner, _ = facts
    path = store.path(owner.epoch)
    fact = store.read(owner.epoch)
    fact['owner'] = {**fact['owner'], 'epoch': 'foreign'}
    store.journal._write(path, fact)
    with pytest.raises(SandboxCoordinationUnknown, match='identity mismatch'):
        store.read(owner.epoch)
    path.unlink()
    with pytest.raises(SandboxCoordinationUnknown, match='must exist'):
        store.permits_pre_execution_fallback(owner)


@pytest.mark.parametrize('condition', ['recorded_stopped', 'boot_changed', 'unreadable_proc'])
def test_process_observation_requires_direct_evidence_or_retains_unknown(facts, monkeypatch, condition):
    import runtime.sandbox_owner as module
    store, owner, process = facts
    current = dict(process)
    if condition == 'recorded_stopped':
        store.record_process_stopped()
    elif condition == 'boot_changed':
        current['boot_id'] = 'new-boot'
    else:
        monkeypatch.setattr(module, 'process_start_ticks', Mock(side_effect=PermissionError('denied')))
    observer = SandboxOwnerObserver(Mock(), replace(owner, epoch='new'), current)
    assert observer.process_stopped(store.read(owner.epoch)) is (condition != 'unreadable_proc')


def test_proc_identity_handles_parentheses_and_rejects_invalid_pid(monkeypatch):
    import runtime.sandbox_owner as module
    path = Mock()
    path.read_text.side_effect = ['123 (runtime (worker)) ' + ' '.join(['S'] + ['0'] * 18 + ['42']), 'boot\n']
    monkeypatch.setattr(module, 'Path', Mock(return_value=path))
    with pytest.raises(ValueError):
        module.process_start_ticks(0)
    identity = module.process_identity('container', 'runtime')
    assert identity['start_ticks'] == '42' and identity['boot_id'] == 'boot'
    assert identity['container_id'] == 'container' and identity['container_name'] == 'runtime'


@pytest.mark.parametrize('uid,container,finished,expected', [
    ('uid', 'container-a', '2026-01-01T00:00:00Z', True),
    ('other', 'container-a', '2026-01-01T00:00:00Z', False),
    ('uid', 'replacement', '2026-01-01T00:00:00Z', False),
    ('uid', 'container-a', None, False),
])
def test_deleted_owner_needs_exact_exit_history(facts, mocker, uid, container, finished, expected):
    store, old, process = facts
    fact = store.read(old.epoch)
    fact['process']['resource_version'] = '9234'
    api = Mock()
    missing = RuntimeError()
    missing.status = 404
    api.read_namespaced_pod.side_effect = missing
    watcher = mocker.patch('kubernetes.watch.Watch').return_value
    status = {'name': process['container_name'], 'containerID': container,
              'state': {'terminated': {'finishedAt': finished}}}
    pod = {'metadata': {'uid': uid, 'namespace': old.namespace, 'name': old.pod_name},
           'status': {'containerStatuses': [status]}}
    watcher.stream.return_value = iter([{'type': 'DELETED', 'raw_object': pod}])
    observer = SandboxOwnerObserver(lambda: nullcontext(api), replace(old, pod_uid='new'), process)
    assert observer.process_stopped(fact) is expected
    assert watcher.stream.call_args.kwargs['resource_version'] == '9234'
    watcher.stop.assert_called_once()
    watcher.stream.side_effect = TimeoutError()
    assert not observer.process_stopped(fact)


def test_renewed_owner_observation_keeps_first_watch_cursor(facts):
    original, old, process = facts
    store = SandboxOwnerFacts(original.journal, replace(old, epoch='new'))
    store.initialize(dict(process, resource_version='123'))
    assert store.initialize(dict(process, resource_version='456'))['process']['resource_version'] == '123'
    with pytest.raises(SandboxCoordinationUnknown):
        store.initialize(dict(process, pid=999, resource_version='456'))
