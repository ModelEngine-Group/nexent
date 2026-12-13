# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Offline negative-detection tests for D3 fixtures, not product acceptance."""
import importlib.util
import json
import sys
import threading
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import httpx
import pytest

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / 'test-e2e/infra/automation'))

from shared.asset_registry import AssetDependencyError
from shared.factories import model as model_factory
from shared import memory_mock as fixture
from d3.scenarios import scenario_memory_title_automation_scenarios as memory_scenario


def load(name, relative):
    spec = importlib.util.spec_from_file_location(name, ROOT / relative)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


memory_case = load('external_memory_repair', 'test-e2e/cases/AGT-071/test.py')
revision = load('revision_history_repair', 'test-e2e/cases/AGT-AUTO-6A6BC7594487E771/test.py')
server_module = load('external_memory_server_repair', 'test-e2e/infra/mock-services/memory-provider/server.py')


def response(status, body, path='/fixture'):
    return httpx.Response(status, json=body, request=httpx.Request('POST', 'http://fixture' + path))


@pytest.mark.asyncio
@pytest.mark.parametrize('fail_health', [False, True])
async def test_owned_model_uses_configuration_in_current_tenant_and_cleans_on_failure(monkeypatch, fail_health):
    posts = []

    class API:
        async def post(self, path, **kwargs):
            posts.append((path, kwargs))
            return response(200, {})

        async def get(self, path):
            display = posts[0][1]['json']['display_name']
            return response(200, {'data': [{'display_name': display, 'model_type': 'llm', 'model_id': 19}]})

    @asynccontextmanager
    async def api_client(*args, **kwargs):
        assert kwargs['token'] == 'tenant-b-token'
        yield API()

    monkeypatch.setattr(model_factory, 'client', api_client)
    monkeypatch.setattr(model_factory, 'model_request', lambda kind, display_name: {
        'model_name': 'configured-model', 'model_type': kind, 'api_key': 'fixture-secret',
        'base_url': 'https://fixture.example/v1', 'display_name': display_name})
    monkeypatch.setattr(model_factory, 'configured_model', lambda kind: {'id': 'logical-llm'})
    health, register, state = AsyncMock(), Mock(), Mock()
    if fail_health:
        health.side_effect = AssetDependencyError('models', 'llm', detail='unavailable')
    monkeypatch.setattr(model_factory, 'ensure_model_health', health)
    monkeypatch.setattr(model_factory, 'register_asset', register)
    monkeypatch.setattr(model_factory, 'mark_asset_state', state)
    identity = SimpleNamespace(id='tenant_b_admin', tenant_id='b', access_token='tenant-b-token')
    with pytest.raises(AssetDependencyError if fail_health else AssertionError,
                       match='unavailable' if fail_health else 'product boundary'):
        async with model_factory.owned_configured_model(identity, 'API-095') as model_id:
            assert model_id == 19
            raise AssertionError('product boundary')
    assert posts[0][1]['json']['skip_default_backfill'] is True
    assert posts[0][1]['json']['model_name'] == 'configured-model'
    assert register.call_args.kwargs['cleanup']['identity'] == identity.id
    assert health.await_args.args[0] is identity
    assert health.await_args.kwargs == {'force': True}
    assert posts[-1][0] == '/model/delete'
    assert posts[-1][1]['params']['display_name'] == posts[0][1]['json']['display_name']
    assert state.call_args.args[-1] == 'DELETED'


@pytest.mark.asyncio
async def test_memory_embedding_dependency_fails_before_memory_is_created(monkeypatch):
    health = AsyncMock(side_effect=AssetDependencyError('models', 'embedding', detail='TLS connection reset'))
    create = AsyncMock()
    monkeypatch.setattr(memory_scenario, 'model_id', health)
    monkeypatch.setattr(memory_scenario, '_create_agent_memory', create)
    with pytest.raises(AssetDependencyError, match='TLS connection reset'):
        await memory_scenario._memory_agent_context(SimpleNamespace(), 'core')
    health.assert_awaited_once()
    create.assert_not_awaited()


def test_external_memory_final_answer_not_query_or_tool_echo():
    with pytest.raises(AssertionError, match='no completed final answer'):
        memory_case.final_text([{'data': {'type': 'execution_logs', 'content': 'EXTMEM-fixture'}}])
    with pytest.raises(AssertionError, match='runtime error'):
        memory_case.final_text([{'data': {'type': 'error', 'content': 'failure'}},
                                {'data': {'type': 'final_answer', 'content': 'EXTMEM-fixture'}}])
    assert memory_case.final_text([{'data': {'type': 'final_answer', 'content': 'EXTMEM-fixture'}}]) == 'EXTMEM-fixture'


def test_external_memory_accepts_only_its_committed_reclassified_body():
    events = [
        {'data': {'type': 'model_output_thinking', 'content': 'stale answer', 'step_id': 'old', 'attempt_id': 'a'}},
        {'data': {'type': 'model_attempt_control', 'phase': 'rollback', 'step_id': 'old', 'attempt_id': 'a'}},
        {'data': {'type': 'model_output_deep_thinking', 'content': 'private reasoning', 'step_id': 's', 'attempt_id': 'b'}},
        {'data': {'type': 'model_output_thinking', 'content': 'NOT_', 'step_id': 's', 'attempt_id': 'b'}},
        {'data': {'type': 'model_output_thinking', 'content': 'FOUND', 'step_id': 's', 'attempt_id': 'b'}},
        {'data': {'type': 'final_answer', 'content': '', 'answer_phase': 'complete',
                  'reclassify_step': True, 'step_id': 's'}},
        {'data': {'type': 'final_answer', 'content': 'wrong child', 'invocation_id': 'child'}},
    ]
    assert memory_case.final_text(events) == 'NOT_FOUND'
    events[5]['data']['reclassify_step'] = False
    with pytest.raises(AssertionError, match='without a nonempty answer'):
        memory_case.final_text(events)


@pytest.mark.parametrize('text', ['', '请确认其他字段是否同步'])
def test_clarification_history_matches_ui_text_not_data_card(text):
    result = {'final_text': text, 'nl2a_payloads': [{'questions': [{'question_id': 'sync_fields'}]}]}
    history = revision.confirmation_history('modify duty', result)
    assert history == [{'role': 'user', 'content': 'modify duty'}, {'role': 'assistant', 'content': text}]
    assert 'sync_fields' not in json.dumps(history), 'Invisible card was injected as assistant prose'


@pytest.mark.asyncio
async def test_memory_control_cleanup_is_scoped_and_uses_actual_plugin_keys():
    credential = 'ephemeral-offline-fixture-credential'
    server = server_module.MemoryServer(('127.0.0.1', 0), credential)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    url = f'http://127.0.0.1:{server.server_port}'
    try:
        async with httpx.AsyncClient(base_url=url, headers={'Authorization': 'Token ' + credential,
                                    'X-Org-Id': 'owned'}, trust_env=False) as api:
            mock = fixture.MemoryMock(api, {'plugin': 'mem0', 'endpoint': url, 'api_key': credential}, 'user', 'owned')
            params = mock.provider_params()
            assert params['plugin.base_url'] == url and 'plugin.endpoint' not in params
            assert params['plugin.org_id'] == 'owned'
            mock.provider_params(org='owned-empty')
            payload = {'messages': [{'role': 'user', 'content': 'lookup answer'}], 'user_id': 'user', 'infer': False}
            assert (await api.post('/v3/memories/add/', json=payload)).status_code == 200
            assert (await api.post('/v3/memories/add/', headers={'X-Org-Id': 'foreign'}, json=payload)).status_code == 200
            await mock.fault(503)
            assert (await api.post('/v3/memories/search/', json={'query': 'lookup', 'filters': {'user_id': 'user'}})).status_code == 503
            await mock.cleanup()
            own = await api.post('/v3/memories/search/', json={'query': 'lookup', 'filters': {'user_id': 'user'}})
            other = await api.post('/v3/memories/search/', headers={'X-Org-Id': 'foreign'},
                                   json={'query': 'lookup', 'filters': {'user_id': 'user'}})
            assert own.json()['results'] == []
            assert len(other.json()['results']) == 1, 'Cleanup touched another org'
    finally:
        server.shutdown()
        server.server_close()
        thread.join(3)


def test_memory_conflicting_credentials_do_not_silently_override(monkeypatch):
    monkeypatch.setattr(fixture, 'load_secret_env', lambda: {'NEXENT_EXTERNAL_MEMORY_API_KEY': 'first'})
    monkeypatch.setattr(fixture, 'load_config_env', lambda *args, **kwargs: {})
    monkeypatch.setenv('NEXENT_EXTERNAL_MEMORY_PLUGIN', 'mem0')
    monkeypatch.setenv('NEXENT_EXTERNAL_MEMORY_ENDPOINT', 'http://fixture')
    monkeypatch.setenv('NEXENT_EXTERNAL_MEMORY_API_KEY', 'second')
    with pytest.raises(AssetDependencyError, match='Conflicting'):
        fixture.memory_settings()


@pytest.mark.asyncio
@pytest.mark.parametrize('break_proof', [None, 'echo', 'wire', 'error_code', 'hot_update'])
async def test_external_memory_workflow_requires_each_independent_proof(monkeypatch, break_proof):
    class Mock:
        settings = {'api_key': 'ephemeral-mock-credential'}
        org = 'owned-org'
        count, status, delay = 0, 200, 0

        def __init__(self):
            self.current_org = self.org
            self.searches = {}

        def provider_params(self, org=None):
            return {'plugin.name': 'mem0', 'plugin.base_url': 'http://fixture',
                    'plugin.api_key': self.settings['api_key'], 'plugin.org_id': org or self.org}

        async def counts(self, org=None):
            return {'search': self.searches.get(org or self.org, 0)}

        async def fault(self, status=200, delay=0):
            self.status, self.delay = status, delay

    mock = Mock()

    class API:
        marker, local_marker, published = '', '', False

        def __init__(self):
            self.seeds = {}
            self.tenant_memory = True
            self.user_memory = False
            self.disabled_agents = set()
            self.draft_memory = True
            self.published_memory = True

        async def post(self, path, json):
            if path.endswith('/publish'):
                self.published = True
                self.published_memory = self.draft_memory
                return response(200, {'version_no': 1})
            if path == '/memory/config/set':
                assert json['key'] == 'MEMORY_SWITCH'
                self.user_memory = json['value']
            if path == '/memory/config/disable_agent':
                self.disabled_agents.add(int(json['agent_id']))
            if path == '/agent/update' and 'enable_memory' in json:
                self.draft_memory = json['enable_memory']
            if path == '/memory/long-term/user/versions':
                self.local_marker = json['content'].split()[-1]
                return response(201, {'version_id': 25})
            if path == '/memory/providers':
                assert 'plugin.base_url' in json['params'] and 'plugin.endpoint' not in json['params']
                assert json['enabled'] is True
                return response(200, {'provider_config_id': 13})
            if path.endswith('/test-ingest'):
                unit = json['units'][0]
                assert unit['event_type'] == 'memory_stored' and unit['unit_type'] == 'text'
                self.marker = unit['unit_content'].split()[-1]
                self.seeds.setdefault(mock.current_org, []).append((unit['unit_content'].split()[2], self.marker))
                return response(200, {'accepted_count': 1, 'rejected_count': 0})
            if path.endswith('/test-search'):
                if mock.status != 200 or mock.delay:
                    return response(400, {'detail': 'controlled Provider error'})
                return response(200, {'items': [{'content': answer, 'is_external': True}
                    for lookup, answer in self.seeds.get(mock.current_org, []) if lookup in json['query']]})
            return response(200, {})

        async def put(self, path, json):
            if path == '/memory/config/tenant-switch':
                self.tenant_memory = json['enabled']
            if 'params' in json:
                mock.current_org = json['params']['plugin.org_id']
            return response(200, {})

        async def delete(self, path):
            assert path.startswith('/memory/config/disable_agent/')
            self.disabled_agents.remove(int(path.rsplit('/', 1)[1]))
            return response(200, {})

        async def get(self, path, **kwargs):
            if path == '/memory/config/tenant-switch':
                return response(200, {'enabled': self.tenant_memory, 'can_edit': True})
            if path == '/memory/long-term/user':
                return response(200, {'empty': not bool(self.local_marker),
                                      'version': {'content': self.local_marker}})
            if path == '/memory/context':
                return response(200, {'user_long_term': [{'content': self.local_marker}] if self.local_marker else []})
            code = 'timeout' if mock.delay else 'provider_error'
            if break_proof == 'error_code':
                code = 'unknown'
            return response(200, {'timeout_seconds': 2, 'last_error_code': code, 'params': {'plugin.api_key': '***'}})

    api = API()

    @asynccontextmanager
    async def model(*args, **kwargs):
        yield 88

    @asynccontextmanager
    async def agent(*args, **kwargs):
        assert kwargs['model_ids'] == [88]
        yield 77, {'agent_id': 77, 'name': 'owned'}

    async def run(identity, agent_id, query, phase, *, expected_external=None):
        assert api.published, 'Normal memory chat requires the owned published Agent'
        assert not api.marker or api.marker not in query, 'Answer leaked into input'
        assert not api.local_marker or api.local_marker not in query, 'Local answer leaked into input'
        if not (api.tenant_memory and api.user_memory and api.published_memory and agent_id not in api.disabled_agents):
            return 'NOT_FOUND'
        if break_proof != 'wire':
            mock.searches[mock.current_org] = mock.searches.get(mock.current_org, 0) + 1
        if phase.startswith('local-'):
            return api.local_marker
        if phase == 'hot-update':
            return api.marker if break_proof == 'hot_update' else 'NOT_FOUND'
        return query if break_proof == 'echo' else api.marker

    monkeypatch.setattr(memory_case, 'owned_configured_model', model)
    monkeypatch.setattr(memory_case, '_draft_agent', agent)
    monkeypatch.setattr(memory_case, 'run_memory_agent', run)
    monkeypatch.setattr(memory_case, 'write_case_evidence', lambda *args, **kwargs: None)
    identity = SimpleNamespace()
    if break_proof:
        with pytest.raises(AssertionError):
            await memory_case.exercise_external_memory(identity, mock, api)
    else:
        await memory_case.exercise_external_memory(identity, mock, api)
        assert mock.status == 200 and mock.delay == 0


@pytest.mark.asyncio
async def test_external_memory_chat_uses_non_debug_runtime(monkeypatch):
    @asynccontextmanager
    async def conversation(*args):
        yield 101

    class API:
        @asynccontextmanager
        async def stream(self, method, path, json):
            assert method == 'POST' and path == '/agent/run'
            assert json['is_debug'] is False
            assert json['agent_id'] == 77 and json['conversation_id'] == 101
            yield response(200, {})

    @asynccontextmanager
    async def client(*args, **kwargs):
        yield API()

    monkeypatch.setattr(memory_case, 'temporary_conversation', conversation)
    monkeypatch.setattr(memory_case, 'client', client)
    monkeypatch.setattr(memory_case, 'read_sse_with_evidence', AsyncMock(return_value=[
        {'data': {'type': 'final_answer', 'content': 'retrieved answer'}}]))
    identity = SimpleNamespace(access_token='fixture', refresh_token=None)
    assert await memory_case.run_memory_agent(identity, 77, 'lookup', 'test') == 'retrieved answer'
