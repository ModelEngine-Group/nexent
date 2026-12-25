# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
'''D5-SPECIAL: ES vector-store stats failure must fail-open for quota usage.

The durable source-file ledger is the sole quota metric; Elasticsearch physical
size is observability-only. ES/AgentOS statistics failures must never fail the
tenant usage display, while a source-ledger read failure is fail-closed in both
usage reads and document admission. Upload/document admission is source-ledger
only and does not call AgentOS statistics.
'''

from __future__ import annotations

import asyncio
import logging
from contextlib import contextmanager
from time import monotonic
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
import sqlalchemy as sa
from agentos.identity import ServicePrincipal
from agentos.knowledge.collections import KnowledgeCollectionsUsageResult
from contracts.errors.codes import ErrorCode
from contracts.errors.exceptions import AppException
from infrastructure.rdb.knowledge_storage_record import KnowledgeStorageObject
from infrastructure.rdb.tenant_config_record import TenantConfig
from infrastructure.storage.knowledge.catalog import knowledge
from infrastructure.storage.knowledge.document_quota import bind_document_quota
from management.services.knowledge_base import document_admission as admission_module
from management.services.knowledge_base.quota import usage as usage_module
from management.services.knowledge_base.usage import cache as usage_cache
from nexent.storage.errors import Unavailable
from nexent.storage.models import OperationContext


TENANT_ID = 'tenant-d5-failopen'
USER_ID = 'user-d5-failopen'
KB_ID = 1001
INDEX_NAME = 'idx-d5-failopen'

MB = 1024 * 1024
GB = 1024 * 1024 * 1024

SOURCE_BYTES = 4 * MB
TENANT_SOURCE_BYTES = 5 * MB
USER_QUOTA_BYTES = 10 * MB
TENANT_HARD_LIMIT_BYTES = 100 * MB
ES_STORE_SIZE_BYTES = int(1.5 * GB)


def _context() -> OperationContext:
    return OperationContext('quota-failopen', monotonic() + 30)


def _usage_inputs() -> dict:
    rows = [{
        'knowledge_id': KB_ID,
        'index_name': INDEX_NAME,
        'knowledge_name': 'kb-d5-failopen',
        'tenant_id': TENANT_ID,
        'created_by': USER_ID,
        'ingroup_permission': 'PRIVATE',
        'group_ids': '[]',
        'embedding_model_id': None,
        'knowledge_sources': 'elasticsearch',
        'quota_limit_bytes': None,
    }]
    return {
        'knowledge_bases': rows,
        'source_bytes_by_kb': {KB_ID: SOURCE_BYTES},
        'tenant_source_bytes': TENANT_SOURCE_BYTES,
        'hard_limit_bytes': TENANT_HARD_LIMIT_BYTES,
        'hard_limit_readable': '100.0 MB',
        'warning_enabled': True,
        'warning_threshold_pct': 80,
        'critical_threshold_pct': 95,
        'summary': {
            'soft_allocated_total_bytes': 0,
            'soft_allocated_readable': '0 B',
            'oversubscription_ratio': None,
            'kbs_with_quota': 0,
        },
    }


def _usage_service(monkeypatch, statistics_handler):
    async def blocking(name, action, *args, **kwargs):
        assert kwargs.pop('lane') == 'data-process'
        assert kwargs.pop('owner') == 'management.knowledge_base'
        return action(*args, **kwargs)

    monkeypatch.setattr(usage_module, 'run_blocking', blocking)
    reader = SimpleNamespace(
        authorize=Mock(return_value=('USER',)),
        read=Mock(return_value=_usage_inputs()),
    )
    client = SimpleNamespace(knowledge_collection_usage=AsyncMock(side_effect=statistics_handler))
    return usage_module.TenantQuotaUsage(reader=reader, client=client)


def _statistics_success(request, user, tenant):
    return KnowledgeCollectionsUsageResult(items=[{
        'knowledge_id': KB_ID,
        'expected_revision': request.expected_revisions[KB_ID],
        'present': True,
        'statistics': {'record_count': 9, 'size_bytes': ES_STORE_SIZE_BYTES, 'source_count': 3},
    }])


def _statistics_failure(error):
    async def handler(request, user, tenant):
        raise error

    return handler


@pytest.mark.case_id('REL-AUTO-80AA755E2436D269')
@pytest.mark.stage('D5')
def test_es_stats_fail_open_source_ledger_quota(monkeypatch, caplog):
    caplog.set_level(logging.WARNING)
    actor = ServicePrincipal(USER_ID, TENANT_ID)

    async def exercise_usage():
        usage_cache.invalidate_usage_cache()
        try:
            service = _usage_service(monkeypatch, _statistics_success)
            _, usage = await service.read(TENANT_ID, actor, force_refresh=True, detail=True, context=_context())
            assert usage['total_bytes'] == TENANT_SOURCE_BYTES
            assert usage['es_physical_bytes'] == ES_STORE_SIZE_BYTES
            assert usage['es_physical_bytes'] > 0

            for error in (
                AppException(ErrorCode.SYSTEM_SERVICE_UNAVAILABLE, 'ES adapter reported failure'),
                RuntimeError('ES connection refused'),
            ):
                caplog.clear()
                usage_cache.invalidate_usage_cache()
                failing_service = _usage_service(monkeypatch, _statistics_failure(error))
                _, failed_usage = await failing_service.read(
                    TENANT_ID, actor, force_refresh=True, detail=True, context=_context()
                )
                assert failed_usage['total_bytes'] == TENANT_SOURCE_BYTES
                assert failed_usage['es_physical_bytes'] == 0
                assert 'tenant_quota_statistics_unavailable' in caplog.text
                lowered = caplog.text.lower()
                for marker in ('password', 'secret', 'api_key', 'apikey', 'access_key', 'bearer'):
                    assert marker not in lowered

            # A real source-ledger read failure stays fail-closed and must not
            # publish a zero/partial usage snapshot into the cache.
            usage_cache.invalidate_usage_cache()
            ledger_failing_service = _usage_service(monkeypatch, _statistics_success)
            ledger_failing_service.reader.read.side_effect = Unavailable()
            with pytest.raises(Unavailable):
                await ledger_failing_service.read(
                    TENANT_ID, actor, force_refresh=True, detail=True, context=_context()
                )
            assert TENANT_ID not in usage_cache._usage_cache
        finally:
            usage_cache.invalidate_usage_cache()

    # ES statistics are only part of usage display. Document admission below is
    # source-ledger-only and has no AgentOS statistics dependency.
    asyncio.run(exercise_usage())

    engine = sa.create_engine('sqlite://', execution_options={'schema_translate_map': {'nexent': None}})
    try:
        for table in (knowledge, KnowledgeStorageObject.__table__, TenantConfig.__table__):
            table.create(engine)
        with engine.begin() as connection:
            connection.execute(knowledge.insert(), {
                'knowledge_id': KB_ID,
                'tenant_id': TENANT_ID,
                'index_name': INDEX_NAME,
                'created_by': USER_ID,
                'ingroup_permission': 'PRIVATE',
                'delete_flag': 'N',
                'knowledge_sources': 'elasticsearch',
                'quota_limit_bytes': None,
                'version': 1,
            })
            connection.execute(KnowledgeStorageObject.__table__.insert(), {
                'storage_object_id': 1,
                'knowledge_id': KB_ID,
                'index_name': INDEX_NAME,
                'tenant_id': TENANT_ID,
                'bucket_name': 'files',
                'object_name': 'knowledge_base/1.txt',
                'raw_bytes': SOURCE_BYTES,
                'status': 'COMMITTED',
                'delete_flag': 'N',
            })
            for key, value in (
                ('KB_QUOTA_TENANT_HARD_LIMIT_BYTES', str(TENANT_HARD_LIMIT_BYTES)),
                ('PERSONAL_KB_QUOTA_' + USER_ID, str(USER_QUOTA_BYTES)),
            ):
                connection.execute(TenantConfig.__table__.insert(), {
                    'tenant_config_id': connection.execute(
                        sa.select(sa.func.count()).select_from(TenantConfig.__table__)
                    ).scalar_one() + 1,
                    'tenant_id': TENANT_ID,
                    'config_key': key,
                    'config_value': value,
                    'delete_flag': 'N',
                })

        row = {
            'knowledge_id': KB_ID,
            'index_name': INDEX_NAME,
            'tenant_id': TENANT_ID,
            'ingroup_permission': 'PRIVATE',
            'quota_limit_bytes': None,
            'embedding_model_id': 2,
            'knowledge_sources': 'elasticsearch',
            'deletion_request': None,
        }
        reader = SimpleNamespace(knowledge=Mock(return_value=row))

        @contextmanager
        def ports(principal, *, context):
            stores = bind_document_quota(actor, engine)
            try:
                yield stores
            finally:
                for store in stores:
                    store.close()

        admission_module.prepare_document_admission(
            INDEX_NAME, [{'filename': 'new.txt', 'file_size': 1 * MB}], actor,
            context=_context(), reader=reader, ports=ports,
        )
        with pytest.raises(AppException) as over_user:
            admission_module.prepare_document_admission(
                INDEX_NAME, [{'filename': 'new.txt', 'file_size': 8 * MB}], actor,
                context=_context(), reader=reader, ports=ports,
            )
        assert over_user.value.error_code == ErrorCode.TENANT_PERSONAL_KB_QUOTA_EXCEEDED
        assert '12.0 MB' in over_user.value.message

        class _BrokenStore:
            scope = SimpleNamespace(
                service_role='management',
                system=False,
                resource_prefix=None,
                actor_id=USER_ID,
                tenant_id=TENANT_ID,
            )

            def query(self, *args, **kwargs):
                raise Unavailable()

            def sum_by(self, *args, **kwargs):
                raise Unavailable()

            def close(self):
                pass

        @contextmanager
        def broken_read_ports(*args, **kwargs):
            # Ports open normally; the actual ledger/catalog read fails.
            yield [_BrokenStore(), _BrokenStore(), _BrokenStore()]

        with pytest.raises(AppException) as ledger_failure:
            admission_module.prepare_document_admission(
                INDEX_NAME, [{'filename': 'new.txt', 'file_size': 1 * MB}], actor,
                context=_context(), reader=reader, ports=broken_read_ports,
            )
        assert ledger_failure.value.error_code == ErrorCode.TENANT_PERSONAL_KB_QUOTA_UNAVAILABLE
    finally:
        engine.dispose()
