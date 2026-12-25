# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

# Inspect source files, vectors, tasks and Runtime state for one knowledge base.
# Use an operator with edit access and a new private JSONL report path.
# Run in the Management image:
#   python -m deploy.sql.tools.maintain_legacy_knowledge_base inspect \
#     --tenant-id "$TENANT" --user-id "$USER_ID" --knowledge-id "$KB_ID" --output "$REPORT"
# For archive-tasks and migrate-chunk, stop legacy processing first.
# For write operations and revision checks, see the shared guide at nexent/knowledge-base-maintenance/legacy-data-migration.md.

"""Selected KB inventories and explicit migration of standalone legacy chunks."""

import argparse
import asyncio
import json
import logging
import os
from collections import Counter
from pathlib import Path
from time import monotonic
from uuid import uuid4

from contracts.knowledge.maintenance import (
    PENDING_CHECKS,
    RUNTIME_PENDING_CHECKS,
    TASK_PENDING_CHECKS,
    VECTOR_PENDING_CHECKS,
)
from management.services.knowledge_base.source.inspection import (
    KnowledgeSourceInspector,
)
from nexent.core.concurrency import (
    LanePolicy,
    RunCancellationScope,
    ThreadManager,
    clear_default_thread_manager,
    run_blocking,
    set_default_thread_manager,
)
from nexent.storage.errors import Conflict, DeadlineExceeded, InvalidInput
from nexent.storage.models import OperationContext

from agentos.identity import ServicePrincipal

logger = logging.getLogger(__name__)


def _emit(stream, value):
    stream.write(json.dumps(value, ensure_ascii=True) + '\n')
    stream.flush()


def _scan_sources(args, scope, context, emit):
    inspector = KnowledgeSourceInspector(cancellation_scope=scope)
    cursor, revision, count, issues = None, None, 0, 0
    deletion_evidence = Counter()
    while True:
        page = inspector.page(args.knowledge_id, ServicePrincipal(args.user_id, args.tenant_id),
            cursor=cursor, page_size=args.page_size, context=context)
        if revision is not None and page.knowledge_revision != revision: raise Conflict()
        revision = page.knowledge_revision
        context.remaining()
        emit({'kind': 'source_page', **page.model_dump(mode='json')})
        count += len(page.files); issues += sum(bool(item.issues) for item in page.files)
        deletion_evidence.update(item.source_deletion_evidence for item in page.files)
        cursor = page.next_cursor
        if cursor is None: break
    return {'files': count, 'files_with_issues': issues, 'source_deletion_evidence_counts': dict(deletion_evidence)}


def _scan_vectors(args, scope, context, emit):
    from management.services.knowledge_base.legacy.vectors import LegacyVectorInspector

    inspector = LegacyVectorInspector(cancellation_scope=scope)
    options = {'resolve_files': True} if getattr(args, 'resolve_files', False) else {}
    return inspector.scan(args.knowledge_id, ServicePrincipal(args.user_id, args.tenant_id),
        lambda page: emit({'kind': 'legacy_vector_page', **page.model_dump(mode='json')}),
        page_size=args.page_size, context=context, **options)


async def _inspect(args, scanner, kind, pending, *, inventory=True):
    actor = ServicePrincipal(args.user_id, args.tenant_id)
    scope = RunCancellationScope()
    context = OperationContext('knowledge-' + kind + '-inspection-' + uuid4().hex, monotonic() + args.timeout, cancelled=scope.stop_event)
    manager = ThreadManager(service_name='management-knowledge-inspection', lane_policies={
        'data-process': LanePolicy('data-process', 1, 0, cancel_grace_seconds=5, shutdown_grace_seconds=15),
    })
    manager.start(); set_default_thread_manager(manager)
    try:
        with os.fdopen(os.open(args.output, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), 'w', encoding='utf-8', newline='\n') as stream:
            report_kind = kind + '_inventory' if inventory else kind
            _emit(stream, {'kind': report_kind + '_start', 'operation_id': context.operation_id,
                'knowledge_id': args.knowledge_id, 'tenant_id': actor.tenant_id, 'actor_id': actor.user_id,
                'pending_checks': list(pending), 'migration_ready': False,
                **({'legacy_quiesced': getattr(args, 'legacy_quiesced', False)} if kind == 'legacy_task_archive' else {})})
            async with asyncio.timeout(context.remaining()):
                emit = lambda value: _emit(stream, value)
                if asyncio.iscoroutinefunction(scanner):
                    result = await scanner(args, scope, context, emit)
                else:
                    result = await run_blocking('knowledge-' + kind + '-inspection', scanner, args, scope, context,
                        emit, lane='data-process', owner='management.knowledge.maintenance')
            result = {'kind': report_kind + '_finished', 'operation_id': context.operation_id,
                **({'scan_complete': True} if inventory else {}),
                **result, 'pending_checks': list(pending), 'migration_ready': False}
            _emit(stream, result)
            return result
    except TimeoutError as error:
        raise DeadlineExceeded(operation_id=context.operation_id) from error
    finally:
        scope.cancel()
        clear_default_thread_manager(manager)
        if (await manager.shutdown(timeout=15)).stuck_execution_ids:
            raise RuntimeError('Knowledge inspection worker did not exit')


async def inspect_sources(args):
    return await _inspect(args, _scan_sources, 'source', PENDING_CHECKS)


async def inspect_vectors(args):
    scanner = _verify_vector_files if getattr(args, 'verify_files', False) else _scan_vectors
    return await _inspect(args, scanner, 'legacy_vector', VECTOR_PENDING_CHECKS)


async def _verify_vector_files(args, scope, context, emit):
    from management.services.knowledge_base.legacy.migration import LegacyMigrationService
    from management.services.knowledge_base.legacy.vectors import LegacyVectorInspector

    actor = ServicePrincipal(args.user_id, args.tenant_id)
    inspector = LegacyVectorInspector(cancellation_scope=scope)
    service = LegacyMigrationService(cancellation_scope=scope)
    matched, document_counts, receipts = {}, Counter(), Counter()

    def record(page):
        for document in page.documents:
            link = document.file_link
            if link is None or link.status != 'matched':
                continue
            previous = matched.setdefault(link.file_id, link)
            if (previous.lifecycle_revision, previous.source_generation) != (link.lifecycle_revision, link.source_generation):
                raise Conflict()
            document_counts[link.file_id] += 1
        emit({'kind': 'legacy_vector_page', **page.model_dump(mode='json')})

    result = await run_blocking('legacy-vector-file-inventory', inspector.scan, args.knowledge_id, actor, record,
        page_size=args.page_size, resolve_files=True, context=context, lane='data-process', owner=__name__)
    for file_id, link in sorted(matched.items()):
        context.remaining()
        status = await service.verify_rebuilt_file(args.knowledge_id, link, actor, context=context)
        receipts[status] += 1
        emit({'kind': 'legacy_vector_file_publication', 'file_id': file_id, 'status': status,
            'source_generation': link.source_generation, 'lifecycle_revision': link.lifecycle_revision,
            'legacy_documents': document_counts[file_id]})
    return {**result, 'file_publication_counts': dict(receipts)}


def _scan_tasks(args, scope, context, emit):
    from management.services.knowledge_base.legacy.tasks import LegacyTaskInspector

    inspector = LegacyTaskInspector(cancellation_scope=scope)
    return inspector.scan(args.knowledge_id, ServicePrincipal(args.user_id, args.tenant_id),
        lambda page: emit({'kind': 'legacy_task_page', **page.model_dump(mode='json')}), page_size=args.page_size, context=context)


def _archive_tasks(args, scope, context, emit):
    from management.services.knowledge_base.legacy.tasks import LegacyTaskInspector

    if getattr(args, 'legacy_quiesced', False) is not True:
        raise InvalidInput()
    return LegacyTaskInspector(cancellation_scope=scope).scan(args.knowledge_id, ServicePrincipal(args.user_id, args.tenant_id),
        lambda page: emit({'kind': 'legacy_task_archive_page', **page.model_dump(mode='json')}),
        page_size=args.page_size, archive=True, context=context)


async def archive_tasks(args):
    return await _inspect(args, _archive_tasks, 'legacy_task_archive', TASK_PENDING_CHECKS)


async def inspect_tasks(args):
    return await _inspect(args, _scan_tasks, 'legacy_task', TASK_PENDING_CHECKS)


async def _scan_runtime(args, scope, context, emit):
    from management.services.knowledge_base.runtime_inspection import (
        RuntimeKnowledgeInspector,
    )

    return await RuntimeKnowledgeInspector().scan(args.knowledge_id, ServicePrincipal(args.user_id, args.tenant_id),
        lambda page: emit({'kind': 'runtime_page', **page.model_dump(mode='json')}), page_size=args.page_size,
        include_vector_media=getattr(args, 'include_vector_media', False), context=context)


async def inspect_runtime(args):
    return await _inspect(args, _scan_runtime, 'runtime', RUNTIME_PENDING_CHECKS)


async def _migrate_chunk(args, scope, context, emit):
    from management.services.knowledge_base.legacy.chunk_migration import LegacyChunkMigration

    return await LegacyChunkMigration(cancellation_scope=scope).migrate(
        args.knowledge_id, args.document_id, args.collection_revision, args.document_revision,
        ServicePrincipal(args.user_id, args.tenant_id), legacy_quiesced=args.legacy_quiesced, context=context,
    )


async def migrate_chunk(args):
    return await _inspect(args, _migrate_chunk, 'legacy_chunk_migration', VECTOR_PENDING_CHECKS, inventory=False)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    actions = {'inspect': inspect_sources, 'inspect-vectors': inspect_vectors, 'inspect-tasks': inspect_tasks,
        'inspect-runtime': inspect_runtime, 'archive-tasks': archive_tasks, 'migrate-chunk': migrate_chunk}
    for command in actions:
        description = 'Migrate one standalone legacy chunk' if command == 'migrate-chunk' else 'Read-only knowledge inventory'
        inspect = commands.add_parser(command, help=description)
        if command == 'inspect-runtime':
            inspect.add_argument('--include-vector-media', action='store_true',
                help='Count stored text, image, and unclassified vectors without reading documents')
        if command == 'inspect-vectors':
            inspect.add_argument('--resolve-files', action='store_true',
                help='Relate old vectors to exact Management lifecycle rows without opening sources')
            inspect.add_argument('--verify-files', action='store_true',
                help='Resolve files and verify current Runtime publication through AgentOS')
        if command == 'archive-tasks':
            inspect.add_argument('--legacy-quiesced', action='store_true', required=True,
                help='Operator confirms old admission and workers are stopped and drained; export includes private contents')
        if command == 'migrate-chunk':
            inspect.add_argument('--legacy-quiesced', action='store_true', required=True,
                help='Operator confirms legacy writers are stopped and drained')
            inspect.add_argument('--document-id', required=True, help='Exact historical Elasticsearch document ID')
            inspect.add_argument('--collection-revision', required=True, help='Collection revision from inspect-vectors')
            inspect.add_argument('--document-revision', required=True, help='Document revision from inspect-vectors')
        inspect.add_argument('--tenant-id', required=True)
        inspect.add_argument('--user-id', required=True, help='Actual operator; current membership and edit DAC are required')
        inspect.add_argument('--knowledge-id', type=int, required=True)
        inspect.add_argument('--output', type=Path, required=True, help='New JSONL report path; existing reports are never overwritten')
        inspect.add_argument('--page-size', type=int, default=1 if command == 'archive-tasks' else 100)
        inspect.add_argument('--timeout', type=int, default=300, help='Total deadline in seconds, at most 3600')
    args = parser.parse_args(argv)
    if (not 1 <= args.page_size <= 1000 or not 1 <= args.timeout <= 3600 or args.knowledge_id <= 0
        or any(not value.strip() or len(value) > 100 for value in (args.tenant_id, args.user_id))):
        parser.error('Select one KB, nonempty operator/tenant, page size 1..1000, and timeout 1..3600')
    try:
        action = actions[args.command]
        result = asyncio.run(action(args))
        print(json.dumps(result))
        return 0
    except (TimeoutError, DeadlineExceeded) as error:
        logger.warning('knowledge_source_inspection_timeout operation_id=%s phase=%s threshold_seconds=%s exception_type=%s',
                       getattr(error, 'operation_id', None), args.command,
                       args.timeout, type(error).__name__)
        return 1
    except KeyboardInterrupt:
        return 130
    except Exception as error:  # noqa: BLE001 -- The CLI must redact unexpected driver exception messages.
        logger.error('knowledge_source_inspection_failed exception_type=%s', type(error).__name__)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
