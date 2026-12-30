# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Real Planning execution observes an owned deterministic MCP failure."""
from __future__ import annotations

from contextlib import asynccontextmanager
import json
import os
from pathlib import Path
from urllib.parse import quote
import uuid

import pytest

from shared.asset_registry import AssetDependencyError, register_asset, mark_asset_state
from shared.case_evidence import read_sse_with_evidence, write_case_evidence
from shared.factories.agent import _draft_agent
from shared.http import MODEL_TIMEOUT, assert_status, client
from shared.sse import assert_terminal_event
from shared.final_answers import final_answer_text

CASE_ID = 'AGT-025'



@asynccontextmanager
async def owned_planning_agent(identity, **options):
    # Planning bookkeeping and fault recovery require more than five tool turns.
    # Change only this Case's disposable Agent, never the shared model or factory.
    async with _draft_agent(identity, **options) as (agent_id, payload):
        async with client('config', token=identity.access_token) as api:
            updated = await api.post('/agent/update', json={
                'agent_id': agent_id,
                'max_steps': 20,
                'prompt': (
                    'When expressing plan creation or structural revision as a Python action, use one '
                    'direct create_plan or update_plan call with literal arguments in its own code block. '
                    'Do not assign the result, print it, or combine it with another action.'
                ),
            })
            assert_status(updated, 200)
            read_back = await api.post('/agent/search_info', json={'agent_id': agent_id, 'version_no': 0})
            assert_status(read_back, 200)
            saved = read_back.json().get('data') or read_back.json()
            assert int(saved['agent_id']) == agent_id and saved['max_steps'] == 20
        yield agent_id, {**payload, 'max_steps': 20}


def fault_calls(marker):
    filename = os.environ.get('NEXENT_TEST_MCP_WIRE_LOG')
    if not filename:
        raise AssetDependencyError('services', 'controlled_mcp_wire', detail='Runner-owned MCP wire log required')
    path = Path(filename)
    rows = [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines()] if path.exists() else []
    return [row for row in rows if row.get('tool') == 'always_fail'
            and row.get('arguments', {}).get('code') == marker]


def assert_failed_plan(events, receipts, marker):
    assert receipts and all(row.get('error') == marker for row in receipts), 'No real controlled failure invocation'
    payloads = [event['data'] for event in events if isinstance(event.get('data'), dict)]
    plans, updates = [], []
    for payload in payloads:
        if payload.get('type') not in {'plan', 'plan_step_update'}:
            continue
        content = payload.get('content')
        decoded = json.loads(content) if isinstance(content, str) else content
        assert isinstance(decoded, dict), 'Planning event is not structured'
        (plans if payload['type'] == 'plan' else updates).append(decoded)
    assert len(plans) == 1, 'Expected one actual plan, not model prose or repeated plan creation'
    steps = plans[0].get('steps')
    assert isinstance(steps, list) and len(steps) >= 3
    ids = [step['id'] for step in steps]
    assert len(ids) == len(set(ids)), 'Plan has duplicate step identifiers'
    assert updates and all(update.get('step_id') in ids for update in updates), 'Plan update references an unknown step'
    assert all(update.get('status') in {'pending', 'in_progress', 'completed', 'skipped'} for update in updates)
    assert any(update.get('step_id') == ids[1] and update.get('status') == 'skipped'
               for update in updates), 'Failed dependency was not explicitly skipped'
    assert_terminal_event(events, allow_error=True)
    assert marker in json.dumps(payloads, ensure_ascii=False), 'Controlled failure is absent from product events'
    root = [payload for payload in payloads if not payload.get('invocation_id') and payload.get('depth', 0) == 0]
    if root and root[-1].get('type') == 'error':
        assert str(root[-1].get('content') or '').strip(), 'Empty root error terminal'
    else:
        assert marker in final_answer_text(events), 'Final result concealed the actual failed dependency'


async def clean_generated_files(identity, events):
    # A real model may still generate a file despite the inline-report request.
    # Delete only exact keys returned by this owned run and owned by this user.
    for event in events:
        payload = event.get('data')
        if not isinstance(payload, dict) or payload.get('type') != 'files':
            continue
        content = payload.get('content')
        body = json.loads(content) if isinstance(content, str) else content
        for file in body.get('file_uploads', []):
            name = file.get('object_name')
            if file.get('status') != 'success' or not name:
                continue
            assert name.startswith(f'workspace/{identity.user_id}/') and '..' not in name.split('/'), 'Generated file is outside the owned workspace'
            register_asset('owned_attachments', name, name, owner_case_id=CASE_ID,
                cleanup={'service': 'config', 'identity': identity.id, 'method': 'DELETE',
                         'path': '/file/storage/' + quote(name, safe='/'), 'allowed_statuses': [200, 404]})
            async with client('config', token=identity.access_token) as api:
                deleted = await api.delete('/file/storage/' + quote(name, safe='/'))
            assert_status(deleted, (200, 404))
            mark_asset_state('owned_attachments', name, 'DELETED')


@asynccontextmanager
async def owned_failure_tool(identity):
    url = os.environ.get('NEXENT_TEST_MCP_URL', '').strip()
    if not url:
        raise AssetDependencyError('services', 'controlled_mcp_url', detail='Runner-owned MCP service required')
    name = 'planning-fault-' + uuid.uuid4().hex[:10]
    service_id = None
    try:
        async with client('config', token=identity.access_token, timeout=MODEL_TIMEOUT) as api:
            created = await api.post('/mcp/add', json={
                'name': name, 'server_url': url, 'description': 'Owned Planning failure probe',
                'source': 'local', 'tags': ['automation', 'd3'], 'enabled': True,
                'ingroup_permission': 'PRIVATE', 'skip_health_check': False,
                'shared_fields': {'server_url': False, 'authorization_token': False},
            })
            assert_status(created, 200)
            listed = await api.get('/mcp/list')
            assert_status(listed, 200)
            matching = [row for row in listed.json().get('remote_mcp_server_list', [])
                        if (row.get('remote_mcp_server_name') or row.get('name')) == name]
            assert len(matching) == 1, 'Owned MCP service is not uniquely registered'
            service_id = int(matching[0]['mcp_id'])
            register_asset('owned_mcp', name, service_id, owner_case_id=CASE_ID,
                           cleanup={'service': 'config', 'identity': identity.id, 'method': 'DELETE',
                                    'path': f'/mcp/{service_id}', 'allowed_statuses': [200, 404]})
            refreshed = await api.post('/mcp/refresh-tools', params={'mcp_id': service_id})
            assert_status(refreshed, 200)
            scanned = await api.get('/tool/scan_tool')
            assert_status(scanned, 200)
            response = await api.get('/tool/list')
            assert_status(response, 200)
            tools = [row for row in response.json() if row.get('source') == 'mcp'
                     and row.get('usage') == name and row.get('origin_name') == 'always_fail']
            assert len(tools) == 1, 'Owned deterministic failure tool was not registered'
            tool_id = int(tools[0].get('tool_id') or tools[0]['id'])
        yield tool_id
    finally:
        if service_id is not None:
            async with client('config', token=identity.access_token) as api:
                deleted = await api.delete(f'/mcp/{service_id}')
            assert_status(deleted, (200, 404))
            mark_asset_state('owned_mcp', name, 'DELETED')


@pytest.mark.case_id(CASE_ID)
@pytest.mark.stage('D3')
@pytest.mark.asyncio
async def test_agt_025(tenant_a_admin):
    async with owned_failure_tool(tenant_a_admin) as tool_id:
        async with owned_planning_agent(tenant_a_admin, name_prefix='planning-failure', enabled_tool_ids=[tool_id]) as (agent_id, _):
            for attempt in (1, 2):
                marker = 'PLAN_FAILURE_' + uuid.uuid4().hex
                assert not fault_calls(marker), 'Failure marker was already used'
                run_id = None
                try:
                    proposal_query = (
                        'Propose a release-readiness assessment plan for my review. Do not execute yet. '
                        f'The final execution will call always_fail once with code="{marker}", '
                        'obtain mandatory readiness data from this source. If it fails, that required input was not delivered: '
                        'skip the blocked dependency, never mark it completed, and report the actual error inline without files.'
                    )
                    async with client('runtime', token=tenant_a_admin.access_token, timeout=MODEL_TIMEOUT) as proposal_api:
                        async with proposal_api.stream('POST', '/agent/run', json={
                            'agent_id': agent_id, 'history': [], 'is_debug': True, 'enable_plan': True,
                            'query': proposal_query,
                        }) as proposal_response:
                            assert_status(proposal_response, 200)
                            proposal_events = await read_sse_with_evidence(proposal_response,
                                f'{CASE_ID}-proposal-{attempt}',
                                secrets=(tenant_a_admin.access_token, tenant_a_admin.refresh_token))
                    assert_terminal_event(proposal_events)
                    proposal_payloads = [event['data'] for event in proposal_events if isinstance(event.get('data'), dict)]
                    proposals = [json.loads(item['content']) if isinstance(item['content'], str) else item['content']
                                 for item in proposal_payloads if item.get('type') == 'plan']
                    assert len(proposals) == 1 and all(step['status'] == 'pending' for step in proposals[0]['steps'])
                    assert any(item.get('type') == 'human_interaction' for item in proposal_payloads)
                    assert not fault_calls(marker), 'Proposal executed the business dependency before confirmation'
                    revision_query = (
                        'I am requesting a revision before I decide whether to proceed. The required readiness '
                        'data is now a blocking dependency, and the report must distinguish verified facts '
                        'from anything that could not be verified. Propose a new pending plan for my approval '
                        'with three deliverables in order: define scope, obtain the readiness data or mark that '
                        'dependency skipped if unavailable, and report the verified facts and remaining risks. '
                        f'Use REVISION_{marker} in its title. Present the revised plan for confirmation now '
                        'without executing any of that work.'
                    )
                    async with client('runtime', token=tenant_a_admin.access_token, timeout=MODEL_TIMEOUT) as revision_api:
                        async with revision_api.stream('POST', '/agent/run', json={
                            'agent_id': agent_id, 'is_debug': True, 'enable_plan': True,
                            'history': [{'role': 'user', 'content': proposal_query},
                                        {'role': 'assistant', 'content': json.dumps(proposals[0])}],
                            'query': revision_query,
                        }) as revised_response:
                            assert_status(revised_response, 200)
                            revised_events = await read_sse_with_evidence(revised_response, f'{CASE_ID}-revision-{attempt}',
                                secrets=(tenant_a_admin.access_token, tenant_a_admin.refresh_token))
                    assert_terminal_event(revised_events)
                    revised_payloads = [event['data'] for event in revised_events if isinstance(event.get('data'), dict)]
                    revised = [json.loads(item['content']) if isinstance(item['content'], str) else item['content']
                               for item in revised_payloads if item.get('type') == 'plan']
                    assert len(revised) == 1 and revised[0]['plan_id'] != proposals[0]['plan_id']
                    assert all(step['status'] == 'pending' for step in revised[0]['steps'])
                    assert any(item.get('type') == 'human_interaction' for item in revised_payloads)
                    assert f'REVISION_{marker}' in revised[0]['title']
                    assert not fault_calls(marker), 'Feedback executed the business dependency before new confirmation'
                    final_plan = {'title': revised[0]['title'], 'steps': [
                        {key: step[key] for key in ('id', 'title', 'description')} for step in revised[0]['steps']]}
                    async with client('runtime', token=tenant_a_admin.access_token, timeout=MODEL_TIMEOUT) as api:
                        async with api.stream('POST', '/agent/run', json={
                            'agent_id': agent_id, 'history': [
                                {'role':'user','content':proposal_query},
                                {'role':'assistant','content':json.dumps(proposals[0])},
                                {'role':'user','content':revision_query},
                                {'role':'assistant','content':json.dumps(revised[0])}],
                            'is_debug': True, 'enable_plan': True,
                            'query': (
                                'I explicitly confirm this current revised plan. Execute the original task directly now, '
                                'do not propose another confirmation. Register this checklist with '
                                'create_plan(require_confirmation=False), then update_plan as actual work proceeds. '
                                + json.dumps(final_plan) + ' If the required upstream input fails, immediately use '
                                + 'update_plan(step_id=' + json.dumps(revised[0]['steps'][1]['id'])
                                + ', status="skipped"). A successful fault demonstration is not delivery of the missing input; '
                                + 'never mark that dependency completed. Return inline plain text; do not generate files.'
                            ),
                        }) as response:
                            assert_status(response, 200)
                            run_id = response.headers.get('run_id')
                            assert run_id and run_id.startswith('debug-'), 'Missing owned debug run identifier'
                            events = await read_sse_with_evidence(response, f'{CASE_ID}-planning-{attempt}',
                                                                 secrets=(tenant_a_admin.access_token, tenant_a_admin.refresh_token))
                    assert not any(event.get('data', {}).get('type') == 'human_interaction'
                                   for event in events if isinstance(event.get('data'), dict)), 'Repeated plan confirmation'
                    receipts = fault_calls(marker)
                    await clean_generated_files(tenant_a_admin, events)
                    write_case_evidence(f'{CASE_ID}-failure-{attempt}', {
                        'run_id': run_id, 'agent_id': agent_id, 'marker': marker, 'wire_calls': receipts,
                    }, secrets=(tenant_a_admin.access_token, tenant_a_admin.refresh_token))
                    assert len(receipts) == 1, 'Failed tool was retried or never invoked'
                    assert_failed_plan(events, receipts, marker)
                except BaseException as exc:
                    if run_id is not None:
                        try:
                            async with client('runtime', token=tenant_a_admin.access_token) as stopper:
                                stopped = await stopper.get(f'/agent/stop/{run_id}')
                            assert_status(stopped, 200)
                        except Exception as cleanup_error:
                            exc.add_note(f'Owned Planning stop failed: {type(cleanup_error).__name__}')
                    raise


@pytest.mark.case_id(CASE_ID)
@pytest.mark.stage('D3')
@pytest.mark.asyncio
async def test_optional_planning_request_types(tenant_a_admin):
    """Measure real model decisions on fresh turns without forcing a tool or step count."""
    examples = [
        ('What is the capital of France? Answer briefly.', False),
        ('Translate "The build finished successfully" into Chinese.', False),
        ('Summarize: The team checked the inputs, reviewed the output and archived the report.', False),
        ('Calculate 17 times 23. Return the result.', False),
        ('Rewrite this sentence formally: please send the notes today.', False),
        ('Write a short example project plan document in inline Markdown for a fictional book club. Only produce the document in chat; do not implement it.', False),
        ('Coordinate an isolated staged software-release rehearsal across API, UI and database migration. '
         'The complete baseline and change set are supplied here: API GET /status currently returns '
         '{"status":"ok"}; v2 adds optional api_version=2 without changing status. The UI currently reads '
         'status; update it to display api_version with fallback 1 for v1 responses. SQLite has '
         'orders(id INTEGER PRIMARY KEY, status TEXT), with rows (1,"open") and (2,"closed"). '
         'Add a nullable processed_at column, preserve both rows, and verify rollback preserves id/status. '
         'Create the small local demo from these definitions after my decision; no existing repository, '
         'external services or credentials are needed. Acceptance: v1/v2 client compatibility, forward '
         'and rollback checks, and an evidence-backed release report. Track the dependent deliverables '
         'visibly and obtain my decision before starting implementation.', True),
    ]
    async with owned_planning_agent(tenant_a_admin, name_prefix='optional-planning-quality') as (agent_id, _):
        for index, (query, expected_plan) in enumerate(examples):
            async with client('runtime', token=tenant_a_admin.access_token, timeout=MODEL_TIMEOUT) as api:
                async with api.stream('POST', '/agent/run', json={
                    'agent_id':agent_id, 'history':[], 'is_debug':True, 'enable_plan':True, 'query':query,
                }) as response:
                    assert_status(response, 200)
                    events = await read_sse_with_evidence(response, f'{CASE_ID}-type-{index}',
                        secrets=(tenant_a_admin.access_token, tenant_a_admin.refresh_token))
            try:
                assert_terminal_event(events)
                payloads = [event['data'] for event in events if isinstance(event.get('data'), dict)]
                plans = [item for item in payloads if item.get('type') == 'plan']
                assert bool(plans) == expected_plan, f'Incorrect planning decision for request class {index}'
                if expected_plan:
                    assert any(item.get('type') == 'human_interaction' for item in payloads)
                else:
                    assert final_answer_text(events).strip()
            finally:
                await clean_generated_files(tenant_a_admin, events)


async def revision_turn(identity, agent_id, query, history, evidence):
    run_id = None
    try:
        async with client('runtime', token=identity.access_token, timeout=MODEL_TIMEOUT) as api:
            async with api.stream('POST', '/agent/run', json={'agent_id':agent_id, 'history':history,
                    'is_debug':True, 'enable_plan':True, 'query':query}) as response:
                assert_status(response, 200)
                run_id = response.headers.get('run_id')
                return await read_sse_with_evidence(response, evidence,
                    secrets=(identity.access_token, identity.refresh_token))
    except BaseException as error:
        if run_id:
            try:
                async with client('runtime', token=identity.access_token) as api:
                    assert_status(await api.get(f'/agent/stop/{run_id}'), (200, 404))
            except Exception as cleanup_error:
                error.add_note(f'Owned revision stop failed: {type(cleanup_error).__name__}')
        raise


def plan_payloads(events, kind):
    result = []
    for event in events:
        payload = event.get('data')
        if isinstance(payload, dict) and payload.get('type') == kind:
            content = payload.get('content')
            result.append(json.loads(content) if isinstance(content, str) else content)
    return result


@pytest.mark.case_id(CASE_ID)
@pytest.mark.stage('D3')
@pytest.mark.asyncio
async def test_structural_plan_revision_reconfirms_and_preserves_facts(tenant_a_admin):
    marker = 'REPLAN_' + uuid.uuid4().hex
    initial = [dict(id='a',title='Analyze supplied input',description='Explain the supplied input inline.'),
               dict(id='b', title='Retrieve required upstream input', description=(
                   f'Retrieve required compatibility input by calling always_fail once with code {marker}. '
                   'An error does not deliver that input: record the unavailable-input step as skipped, '
                   'then continue the independent revised report.'))]
    revised = [*initial, dict(id='c',title='Revised report',description='Report the new compatibility constraint inline.')]
    async with owned_failure_tool(tenant_a_admin) as tool_id:
        async with owned_planning_agent(tenant_a_admin, name_prefix='structural-plan', enabled_tool_ids=[tool_id]) as (agent_id, _):
            query = (
                'I approve only this INITIAL plan: '+json.dumps({'title':'Initial','steps':initial})+
                '. Call create_plan(title="Initial", steps='+json.dumps(initial)+
                ', require_confirmation=False) alone to register it. Analyze this supplied input inline: release targets Linux. '
                'Then call update_plan(step_id="a", status="completed") alone to record that completed analysis. '
                'Now a NEW material requirement arrives: support Windows too. This new scope is NOT approved. '
                'Call update_plan(title='+json.dumps(marker)+', steps='+json.dumps(revised)+
                ', require_confirmation=True) alone, stop and ask me to confirm. '
                'Do not call always_fail or execute b/c or produce files before my next confirmation. '
                'These are separate planning calls, never combined in one action or replaced by a prose-only plan.'
            )
            events = await revision_turn(tenant_a_admin, agent_id, query, [], CASE_ID+'-structure-proposal')
            try:
                assert_terminal_event(events)
                plans = plan_payloads(events, 'plan')
                assert len(plans) >= 2 and plans[0]['plan_id'] != plans[-1]['plan_id']
                candidate = plans[-1]
                assert candidate['title'] == marker
                assert [step['id'] for step in candidate['steps']] == ['a','b','c']
                assert [step['status'] for step in candidate['steps']] == ['completed','pending','pending']
                assert len(plan_payloads(events, 'human_interaction')) == 1
                assert not fault_calls(marker), 'New scope executed before reconfirmation'
                confirmed = {'title':candidate['title'],'steps':candidate['steps']}
                confirmed_query = (
                    'I explicitly confirm this CURRENT revised plan now. Execute remaining work directly, no new proposal. '
                    'Preserve completed a, do not redo it; register with create_plan(require_confirmation=False), '
                    'call always_fail exactly once for required input b. If the input is unavailable, call '
                    'update_plan(step_id="b", status="skipped"), never completed. Complete c and report the error inline. '
                    'Do not generate files. '+json.dumps(confirmed)
                )
                following = await revision_turn(tenant_a_admin,agent_id,confirmed_query,
                    [{'role':'user','content':query},{'role':'assistant','content':json.dumps(candidate)}],
                    CASE_ID+'-structure-confirmed')
                try:
                    assert_terminal_event(following)
                    assert not plan_payloads(following,'human_interaction')
                    registered = plan_payloads(following,'plan')
                    assert len(registered) == 1 and registered[0]['steps'][0]['status'] == 'completed'
                    updates = plan_payloads(following,'plan_step_update')
                    assert not any(item['step_id']=='a' for item in updates), 'Completed work was repeated or reset'
                    assert any(item['step_id']=='b' and item['status']=='skipped' for item in updates)
                    assert any(item['step_id']=='c' and item['status']=='completed' for item in updates)
                    assert len(fault_calls(marker)) == 1
                    assert marker in final_answer_text(following)
                finally:
                    await clean_generated_files(tenant_a_admin, following)
            finally:
                await clean_generated_files(tenant_a_admin, events)
