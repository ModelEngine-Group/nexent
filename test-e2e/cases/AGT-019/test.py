# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Verify repeated Stop for missing and owned inactive conversations."""
import pytest

from d3.assets import temporary_conversation
from shared.case_evidence import write_case_evidence
from shared.http import assert_status, client
from shared.resource_ids import absent_numeric_id, _assert_absent_everywhere
from shared.stop_observation import StopObservation, assert_stop_ack, owned_history

CASE_ID = 'AGT-019'


@pytest.mark.case_id(CASE_ID)
@pytest.mark.stage('D3')
@pytest.mark.asyncio
async def test_agt_019(tenant_a_user):
    target = absent_numeric_id(CASE_ID)
    observer = StopObservation(tenant_a_user, CASE_ID)
    empty = {'run_status': None, 'stream_status': None, 'stream_length': 0, 'last_event_id': None}
    try:
        missing_before = observer.read(target)
        observer.record('before_missing_stop', target, missing_before)
        assert missing_before == empty
        async with temporary_conversation(tenant_a_user, 'D3 unknown stop canary') as canary:
            idle_before = observer.read(canary)
            observer.record('before_idle_stop', canary, idle_before)
            assert idle_before == empty
            async with client('runtime', token=tenant_a_user.access_token) as api:
                before = await api.get(f'/conversation/{canary}')
                assert_status(before, 200)
                owned_history(before.json(), canary)
                missing_replies, idle_replies = [], []
                for _ in range(2):
                    response = await api.get(f'/agent/stop/{target}')
                    assert_status(response, 404)
                    body = response.json()
                    assert body['message']['code'] == 'AGENTOS_RUN_NOT_FOUND'
                    missing_replies.append(body)
                    state = observer.read(target)
                    observer.record('after_missing_stop', target, state)
                    assert state == empty, 'Unknown stop created runtime execution or persisted stream state'
                for _ in range(2):
                    response = await api.get(f'/agent/stop/{canary}')
                    assert_status(response, 200)
                    body = response.json()
                    assert_stop_ack(body)
                    assert body.get('already_stopped') is True
                    assert body.get('cancellation_requested', False) is False
                    idle_replies.append(body)
                    state = observer.read(canary)
                    observer.record('after_idle_stop', canary, state)
                    assert state == idle_before, 'Idle stop created runtime execution or persisted stream state'
                after = await api.get(f'/conversation/{canary}')
            assert_status(after, 200)
            owned_history(after.json(), canary)
            assert after.json() == before.json(), 'Stop changed the owned conversation history'
            _assert_absent_everywhere(target)
        write_case_evidence(CASE_ID + '-ack', {
            'missing_replies': missing_replies, 'idle_replies': idle_replies,
            'canary_unchanged': True, 'cleanup_completed': True,
        }, secrets=(tenant_a_user.access_token, tenant_a_user.refresh_token))
    finally:
        observer.close()
