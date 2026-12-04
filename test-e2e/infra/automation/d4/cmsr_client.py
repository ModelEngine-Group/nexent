# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Bounded Python bridge; never prints identity credentials."""
import argparse
import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from shared.cmsr import control, setup, verify_history, history_diagnostics, HistoryVerificationError
from shared.case_evidence import write_case_evidence
from shared.auth import sign_in
from shared.http import client, assert_status


async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('operation', choices=['setup', 'reset', 'state', 'failed', 'success', 'delete', 'history',
                                              'failed-history', 'rename-conversation', 'delete-conversation'])
    parser.add_argument('--nonce')
    parser.add_argument('--mode', choices=['transport', 'semantic'])
    parser.add_argument('--conversation', type=int)
    args = parser.parse_args()
    if args.operation in {'rename-conversation', 'delete-conversation'}:
        identity = await sign_in('tenant_a_admin')
        async with client('config', token=identity.access_token) as api:
            if args.operation == 'rename-conversation':
                response = await api.post('/conversation/rename', json={
                    'conversation_id': args.conversation, 'name': f'CMSR-{args.nonce}',
                })
                assert_status(response, 200)
                assert response.json()['code'] == 0
            else:
                response = await api.delete(f'/conversation/{args.conversation}')
                assert_status(response, (200, 404))
        result = {'verified': True}
    elif args.operation in {'history', 'failed-history'}:
        identity = await sign_in('tenant_a_admin')
        async with client('runtime', token=identity.access_token) as api:
            response = await api.get(f'/conversation/{args.conversation}')
        write_case_evidence('cmsr-history', {
            'http_status': response.status_code,
            'conversation_id': args.conversation,
            'history': history_diagnostics(response.json(), args.nonce) if response.status_code == 200 else None,
        })
        assert_status(response, 200)
        if args.operation == 'history':
            verify_history(response.json(), args.nonce)
        else:
            assistants = [message for row in response.json()['data'] for message in row['message']
                          if message.get('role') == 'assistant']
            assert len(assistants) == 1 and assistants[0]['status'] == 'failed'
            assert not any(part.get('type') == 'parse' or (
                part.get('type') == 'final_answer' and part.get('content')
            ) or f'CMSR_FAILED_{args.nonce}' in str(part.get('content')) for part in assistants[0]['message'])
        result = {'verified': True}
    else:
        result = await setup('CMSR-D4-001', publish=True) if args.operation == 'setup' else await control(
            args.nonce, args.operation, mode=args.mode)
        if args.operation == 'state':
            write_case_evidence('cmsr-provider-state', {
                key: result.get(key) for key in ('calls', 'paused', 'completed', 'expired')
            })
    print(json.dumps(result))


if __name__ == '__main__':
    try:
        asyncio.run(main())
    except Exception as exc:
        print(json.dumps({'error_type': type(exc).__name__,
                          'check': str(exc) if isinstance(exc, HistoryVerificationError) else None}), file=sys.stderr)
        sys.exit(1)
