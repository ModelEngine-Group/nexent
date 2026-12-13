# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Non-browser A2A probes; credentials never cross the JSON stdout boundary."""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from pathlib import Path
from urllib.parse import quote

AUTOMATION = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(AUTOMATION))

from shared.a2a import A2AMock  # noqa: E402
from shared.asset_registry import register_asset, mark_asset_state  # noqa: E402
from shared.auth import sign_in  # noqa: E402
from shared.config import service_url  # noqa: E402
from shared.http import assert_status, client  # noqa: E402
from shared.case_evidence import write_case_evidence  # noqa: E402


class ProbeFailure(AssertionError):
    """Only controller-authored, credential-free diagnostics may be exposed."""


def verify_invocation(response, marker):
    if response.status_code != 200:
        raise ProbeFailure(f'published invocation returned HTTP {response.status_code}')
    payload = response.json()
    message = payload.get('message') or {}
    if message.get('role') != 'ROLE_AGENT' or not message.get('contextId'):
        raise ProbeFailure('published standalone invocation omitted the agent message or its context')
    parts = message.get('parts') or []
    if not parts or any(
        not isinstance(part, dict) or not isinstance(part.get('text'), str) or
        any(field in part for field in ('data', 'raw', 'url'))
        for part in parts
    ):
        raise ProbeFailure('published invocation must contain standard text parts')
    if any(part['text'].lstrip().startswith('Error:') for part in parts):
        raise ProbeFailure('published invocation returned an error text despite HTTP 200')
    answer = ''.join(part['text'] for part in parts)
    if marker not in answer:
        raise ProbeFailure('published invocation omitted the required response marker')


async def run(args):
    if args.command == 'northbound-config':
        return {'northbound_url': service_url('northbound')}
    if args.command in ('config', 'wire'):
        mock = A2AMock()
        try:
            await mock.ready()
            if args.command == 'config':
                return {'product_url': mock.settings['product_url'], 'northbound_url': service_url('northbound')}
            response = await mock.control.get('/__test/observations')
            assert_status(response, 200)
            rows = [row for row in response.json()['items'] if
                    row.get('headers', {}).get('x-nexent-test-run') == args.nonce or
                    (row['agent'] == 'basic' and row['method'] == 'POST' and row['observed_at'] >= args.after)]
            target = Path(os.environ['RESULT_DIR']) / 'a2a-wire'
            target.mkdir(parents=True, exist_ok=True)
            (target / f'{args.nonce}.json').write_text(json.dumps(rows, indent=2), encoding='utf-8')
            return {'get_count': sum(row['method'] == 'GET' for row in rows),
                    'post_count': sum(row['method'] == 'POST' for row in rows),
                    'authenticated': all(row['authenticated'] for row in rows)}
        finally:
            await mock.close()
    async with client('northbound', timeout=600) as external:
        card = await external.get(args.card_url)
        assert_status(card, 200)
        body = card.json()
        assert str(body['version']) == args.version
        # Check the owned endpoint before using any test credential on a URL from the card.
        suffix = f'/nb/a2a/{quote(args.endpoint, safe="")}'
        card_suffix = '/.well-known/agent-card.json'
        if not args.card_url.endswith(suffix + card_suffix):
            raise ProbeFailure('discovery URL does not identify the owned published endpoint')
        configured_base = os.environ.get('NORTHBOUND_EXTERNAL_URL', '').strip().rstrip('/')
        expected = configured_base + suffix if configured_base else args.card_url.removesuffix(card_suffix)
        interfaces = {entry['protocolBinding']: entry['url'] for entry in body['supportedInterfaces']}
        if interfaces.get('HTTP+JSON') != expected or interfaces.get('JSONRPC') != expected + '/v1':
            raise ProbeFailure('Agent Card protocol URLs do not match the expected public entry')
        bearer = body.get('securitySchemes', {}).get('nexentApiKey', {}).get('httpAuthSecurityScheme', {})
        if bearer.get('scheme', '').lower() != 'bearer' or bearer.get('bearerFormat') != 'Nexent API Key':
            raise ProbeFailure('Agent Card must advertise the Nexent API key as an HTTP bearer credential')
        if body.get('securityRequirements') != [{'schemes': {'nexentApiKey': {'list': []}}}]:
            raise ProbeFailure('Agent Card must require its advertised Nexent API key for invocation')
        if args.command == 'card':
            return {'name': body['name'], 'version': body['version'], 'interfaces': body['supportedInterfaces']}
        identity = await sign_in('tenant_a_admin')
        owned_token_id = None
        async with client('config', token=identity.access_token) as api:
            listed = await api.get('/user/tokens', params={'user_id': identity.user_id})
            assert_status(listed, 200)
            tokens = listed.json()['data']
            try:
                # Reuse a readable existing test key; never regenerate and revoke it.
                if tokens:
                    assert tokens[0].get('can_copy'), 'existing key must be readable without replacement'
                    secret = tokens[0]['access_key']
                else:
                    created = await api.post('/user/tokens')
                    assert_status(created, 200)
                    token = created.json()['data']
                    owned_token_id = token['token_id']
                    secret = token['access_key']
                    register_asset('owned_a2a_token', str(owned_token_id), owned_token_id,
                                   owner_case_id='PW-A2A-PUBLISH-01', cleanup={
                                       'service': 'config', 'identity': identity.id, 'method': 'DELETE',
                                       'path': f'/user/tokens/{owned_token_id}', 'allowed_statuses': [200, 404]})
                response = await external.post(interfaces['HTTP+JSON'] + '/message:send', headers={
                    'Authorization': f'Bearer {secret}', 'A2A-Version': '1.0',
                }, json={'message': {'messageId': args.nonce, 'role': 'ROLE_USER',
                                    'parts': [{'text': f'只回复 {args.marker}'}]}})
                payload = response.json() if response.status_code == 200 else {}
                run_id = response.headers.get('X-AgentOS-Run-ID')
                message = payload.get('message') or {}
                parts = [part for part in (message.get('parts') or []) if isinstance(part, dict)]
                write_case_evidence('a2a-published-response', {
                    'http_status': response.status_code,
                    'run_id': run_id,
                    'has_context_id': bool(message.get('contextId')),
                    'part_count': len(parts),
                    'text_part_count': sum('text' in part for part in parts),
                    'data_part_count': sum('data' in part for part in parts),
                    'text_contains_marker': any(args.marker in str(part.get('text') or '') for part in parts),
                }, secrets=(secret, identity.access_token, identity.refresh_token))
                verify_invocation(response, args.marker)
                return {'status': response.status_code, 'marker_verified': True, 'version': body['version'], 'run_id': run_id}
            finally:
                if owned_token_id is not None:
                    assert_status(await api.delete(f'/user/tokens/{owned_token_id}'), (200, 404))
                    mark_asset_state('owned_a2a_token', str(owned_token_id), 'DELETED')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('command', choices=['config', 'northbound-config', 'wire', 'card', 'call'])
    parser.add_argument('--nonce', default='')
    parser.add_argument('--after', default='')
    parser.add_argument('--endpoint', default='')
    parser.add_argument('--card-url', default='')
    parser.add_argument('--version', default='')
    parser.add_argument('--marker', default='')
    args = parser.parse_args()
    try:
        print(json.dumps(asyncio.run(run(args)), ensure_ascii=False))
        return 0
    except Exception as exc:
        # Never include request bodies or credential-bearing representations.
        detail = str(exc) if isinstance(exc, ProbeFailure) else type(exc).__name__
        print(f'A2A probe failed: {detail}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
