# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Run one real system-configuration consumer with a JSON command boundary."""

import asyncio
import json
import os
import sys
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import redis
from infrastructure.system_configuration.repository import SystemConfigurationRepository
from infrastructure.system_configuration.runtime import SystemConfigurationRuntime
from sqlalchemy import create_engine
from sqlalchemy.orm import Session


class _CountQuery:
    def filter(self, *args):
        return self

    def count(self):
        return 1


class _BusinessSession:
    def execute(self, *args, **kwargs):
        return None

    def query(self, *args):
        return _CountQuery()

    def scalar(self, *args):
        return 1


_CONFIG_PROBES = {}


def _config_probe_state():
    if not _CONFIG_PROBES:
        from management.services.automation.scheduler import AgentAutomationScheduler
        from management.services.memory.context import MemoryContextService
        from management.services.memory.dreaming.scheduler import DreamingScheduler

        automation = AgentAutomationScheduler()
        automation._subscribe_configuration()
        dreaming = DreamingScheduler()
        dreaming._subscribe_configuration()
        _CONFIG_PROBES.update(
            automation=automation,
            dreaming=dreaming,
            memory=MemoryContextService(pipeline_enabled=True),
        )
    return _CONFIG_PROBES


def _automation_management_probe():
    from datetime import datetime, timedelta, timezone

    from contracts.agent.automation import (
        AutomationTaskCreateRequest,
        CapabilityResolution,
        ScheduleMode,
        ScheduleRuleType,
        ScheduleTrigger,
    )
    from contracts.errors.exceptions import AutomationScheduleInvalidError
    from tools.automation.confirmation import build_task_record
    from tools.automation.schedule import validate_schedule_policy

    now = datetime.now(timezone.utc)
    trigger = ScheduleTrigger(
        mode=ScheduleMode.RECURRING,
        rule_type=ScheduleRuleType.INTERVAL,
        timezone="UTC",
        start_at=now + timedelta(days=1),
        interval_seconds=1,
    )
    try:
        validate_schedule_policy(trigger, now)
    except AutomationScheduleInvalidError as error:
        min_interval_seconds = error.details["min_interval_seconds"]
    else:
        min_interval_seconds = None
    task = build_task_record(
        AutomationTaskCreateRequest(
            title="config probe",
            agent_id=1,
            instruction="config probe",
            schedule_trigger=trigger,
            conversation_id=1,
        ),
        "tenant-1",
        "user-1",
        {"conversation_id": 1},
        CapabilityResolution(executable=True),
        [],
        None,
    )
    return task["timeout_seconds"], min_interval_seconds


def _dreaming_probe():
    from management.services.memory.dreaming import service as dreaming
    from management.services.memory.dreaming.service import MemoryDreamingService

    service = MemoryDreamingService()
    captured = {}

    def read_cutoff(tenant_id, user_id, deadline=None):
        captured["deadline"] = deadline
        return dreaming._utcnow()

    decision = SimpleNamespace(
        promote=False,
        candidate=SimpleNamespace(memory_id=1, noise=False),
        metrics=SimpleNamespace(signal_count=1, context_diversity=1),
        score=0.0,
        reason="test",
        archive_suggested=False,
    )
    select = MagicMock(return_value=[decision])
    locked = MagicMock()
    locked.__enter__.return_value = True

    with (
        patch.object(
            dreaming.memory_dreaming_db,
            "read_run_state",
            return_value=("running", None, "2026-12-18T00:15:00Z"),
        ),
        patch.object(
            dreaming.memory_dreaming_db,
            "has_other_draft",
            return_value=False,
        ),
        patch.object(
            dreaming.memory_dreaming_db,
            "read_evidence_checkpoint",
            return_value=(None, set()),
        ),
        patch.object(
            dreaming.memory_dreaming_db,
            "read_evidence_cutoff",
            read_cutoff,
        ),
        patch.object(
            dreaming.memory_dreaming_db,
            "try_scope_lock",
            return_value=locked,
        ),
        patch.object(dreaming.memory_dreaming_db, "update_audit", MagicMock()),
        patch.object(dreaming.memory_dreaming_db, "finish_audit", MagicMock()),
        patch.object(dreaming.memory_dreaming_db, "get_thresholds", return_value={}),
        patch.object(dreaming, "dreaming_allowed", return_value=True),
        patch.object(dreaming, "select_candidates", select),
        patch.object(service, "_eligible_source_records", return_value=[]),
        patch.object(service, "_run_light", return_value={}),
        patch.object(
            service,
            "_run_rem",
            return_value=[
                SimpleNamespace(memory_id=1, noise=False, concept_tags=[])
            ],
        ),
    ):
        started = time.monotonic()
        service.run(
            tenant_id="tenant-1",
            user_id="user-1",
            agent_id="agent-1",
            run_id=1,
        )

    return (
        select.call_args.kwargs["recency_half_life_days"],
        captured["deadline"] - started,
    )


def _mmr_probe(pipeline):
    from nexent.memory.models import MemoryLayer, PipelineMemoryRecord, RetrievalSource

    common = "alpha beta gamma delta epsilon zeta"
    records = []
    for index in range(10):
        score = 1.0 - index * 0.01
        records.append(
            PipelineMemoryRecord(
                record_id=str(index + 1),
                content=f"{common} unique{index}",
                score=score,
                fused_score=score,
                source=RetrievalSource.AGENT_SHORT_TERM,
                is_external=False,
                tenant_id="tenant-1",
                layer=MemoryLayer.AGENT,
            )
        )
    for index in range(10):
        score = 0.2 - index * 0.01
        records.append(
            PipelineMemoryRecord(
                record_id=str(index + 11),
                content=f"disjoint{index} separate{index} token{index}",
                score=score,
                fused_score=score,
                source=RetrievalSource.AGENT_SHORT_TERM,
                is_external=False,
                tenant_id="tenant-1",
                layer=MemoryLayer.AGENT,
            )
        )
    return [record.record_id for record in pipeline._mmr.dedupe(records)]


def _visibility_probe():
    from management.api.configuration import tenant_config

    response = tenant_config.get_deployment_version()
    return json.loads(response.body)["hide_home_page"]


async def _mcp_timeout_probe():
    from management.services.tool import validation

    captured = {}
    waits = []

    class FakeClient:
        def __init__(self, transport, timeout):
            captured["tool_timeout"] = timeout

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        def is_connected(self):
            return True

        async def call_tool(self, name, arguments):
            return SimpleNamespace(content=[SimpleNamespace(text="ok")])

    async def fake_wait_for(awaitable, timeout):
        waits.append(timeout)
        return await awaitable

    with (
        patch.object(validation, "_create_mcp_transport", return_value=object()),
        patch.object(validation, "Client", FakeClient),
        patch.object(
            validation,
            "asyncio",
            SimpleNamespace(
                wait_for=fake_wait_for,
                TimeoutError=asyncio.TimeoutError,
            ),
        ),
    ):
        result = await validation._call_mcp_tool(
            "http://example.invalid/mcp",
            "probe",
            {},
        )
    if result != "ok":
        raise AssertionError(f"unexpected MCP probe result: {result}")
    if len(waits) != 2 or waits[1] != captured["tool_timeout"]:
        raise AssertionError(
            f"unexpected MCP timeouts: waits={waits}, client={captured}"
        )
    return waits[0], captured["tool_timeout"]


async def _tag_projection_probe():
    from management.services.knowledge_base import tag_projection as projection
    from management.services.tag.library import TagManagementService
    from management.services.tag.resources import AuthenticatedCaller

    identity = SimpleNamespace(
        resource_type=SimpleNamespace(value="knowledge_document"),
        resource_id="encoded",
        library_code="knowledge_content",
        provider="local",
        knowledge_base_id="kb-1",
        provider_document_id="doc-1",
    )

    async def resolve_mock(*args, **kwargs):
        return identity

    captured = {}

    def fake_project(*args, **kwargs):
        captured["enabled"] = kwargs["enabled"]
        return {"status": "synced", "version": 1, "tag_count": 0}

    with (
        patch.object(
            TagManagementService,
            "_resolve_assignment_resource",
            resolve_mock,
        ),
        patch(
            "management.services.tag.library.TagManagementDB.replace_resource_assignments",
            return_value=[],
        ),
        patch(
            "management.services.knowledge_base.tag_projection.project_document_assignments",
            fake_project,
        ),
    ):
        await TagManagementService.replace_resource_assignments(
            AuthenticatedCaller(
                user_id="user-1",
                authenticated_tenant_id="tenant-1",
                role="ADMIN",
            ),
            "knowledge_document",
            "doc-1",
            [1],
            provider="local",
            knowledge_base_id="kb-1",
        )

    retry_attempts = []

    def fake_retry_project(*args, **kwargs):
        retry_attempts.append(kwargs.get("enabled"))
        return {"status": "synced", "version": 1, "tag_count": 0}

    with (
        patch.object(
            projection.document_tag_projection_db,
            "list_due_projection_states",
            return_value=[
                {
                    "tenant_id": "tenant-1",
                    "provider": "local",
                    "knowledge_base_id": "kb-1",
                    "provider_document_id": "doc-1",
                }
            ],
        ),
        patch(
            "management.services.knowledge_base.tag_projection.project_document_assignments",
            fake_retry_project,
        ),
    ):
        TagManagementService.retry_pending_document_projections("tenant-1", 10)
    return captured["enabled"], len(retry_attempts)


def _knowledge_quota_probe():
    from contracts.errors.exceptions import AppException
    from infrastructure.system_configuration.runtime import get_config_snapshot
    from management.services.knowledge_base.catalog_policy import (
        enforce_catalog_creation,
    )

    snapshot = get_config_snapshot()
    actor = SimpleNamespace(user_id="user-1", tenant_id="tenant-1")

    class Records:
        def __init__(self, counts, roles=("USER",)):
            self.counts = list(counts)
            self.roles = roles

        def count(self, *args, **kwargs):
            return self.counts.pop(0) if self.counts else 0

        def query(self, *args, **kwargs):
            return SimpleNamespace(items=({"user_roles": list(self.roles)},))

    def enforced_limit(counts, roles=("USER",)):
        try:
            enforce_catalog_creation(Records(counts, roles), actor, "probe-kb", None)
        except AppException as error:
            return error.details.get("limit")
        return None

    tenant_limit = snapshot.get("MAX_KNOWLEDGE_BASES_PER_TENANT")
    user_limit = snapshot.get("MAX_KNOWLEDGE_BASES_PER_USER")
    privileged_limit = snapshot.get("MAX_PRIVILEGED_KNOWLEDGE_BASES_PER_USER")
    return {
        "knowledge_base_tenant_limit": enforced_limit([tenant_limit]),
        "knowledge_base_user_limit": enforced_limit([0, user_limit]),
        "knowledge_base_privileged_limit": enforced_limit(
            [0, privileged_limit], ("DEV",)
        ),
        "knowledge_base_creation_below_limits_allowed": enforced_limit(
            [tenant_limit - 1, user_limit - 1, 0]
        )
        is None,
    }


async def _knowledge_upload_limit_probe():
    from contracts.errors.exceptions import AppException
    from infrastructure.system_configuration.runtime import get_config_snapshot
    from management.services.file import service as file_service

    limit_mb = get_config_snapshot().get("MAX_KNOWLEDGE_FILE_SIZE_MB")
    file_size = limit_mb * 1024 * 1024 + 1

    class SizedFile:
        def tell(self):
            return file_size

        def seek(self, *args):
            return 0

    try:
        await file_service._validate_knowledge_file_sizes(
            [SimpleNamespace(filename="probe.bin", file=SizedFile())]
        )
    except AppException as error:
        return error.details.get("limit_mb"), error.details.get("limit_bytes")
    return None, None


def _knowledge_file_limit_probe():
    import io
    from contextlib import contextmanager as _contextmanager

    from agentos.knowledge.protocol import KnowledgeContentGrant, ObjectReference
    from contracts.errors.codes import ErrorCode
    from contracts.errors.exceptions import AppException
    from infrastructure.storage.knowledge import content
    from infrastructure.system_configuration.runtime import get_config_snapshot
    from management.services.file import staged_local_binding
    from management.services.file.cleanse import projection
    from management.services.knowledge_base.source.inspection import (
        KnowledgeSourceInspector,
    )

    context = SimpleNamespace(remaining=lambda: None)
    reference = ObjectReference(
        space="files",
        key="tenant-1/probe.bin",
        version="1",
        sha256="a" * 64,
    )
    inspector_limit = KnowledgeSourceInspector(bucket="probe").max_bytes

    captured = {}

    class Storage:
        def __init__(self, *args, **kwargs):
            pass

        def close(self):
            captured["closed"] = True

    def read_verified(objects, ref, *, sha256, limit, context):
        captured["limit"] = limit
        return b"probe"

    grant = KnowledgeContentGrant(
        knowledge_id=1,
        file_id="b" * 32,
        file_version=1,
        object_ref=reference,
        filename="probe.bin",
    )
    with (
        patch.object(
            content,
            "_configured_environment",
            return_value=SimpleNamespace(MINIO_DEFAULT_BUCKET="probe"),
        ),
        patch.object(content, "S3ObjectStore", Storage),
        patch.object(content, "read_verified_object", read_verified),
    ):
        content.read_knowledge_content(
            SimpleNamespace(tenant_id="tenant-1", user_id="user-1"),
            grant,
            context=context,
            role="runtime",
        )

    class SizedStream:
        def __init__(self, size):
            self.remaining = size

        def read(self, count=-1):
            if count < 0:
                count = self.remaining
            count = min(count, self.remaining)
            self.remaining -= count
            return b"x" * count

    class Objects:
        def __init__(self, size):
            self.size = size

        def stat(self, ref, context=None):
            return SimpleNamespace(
                ref=SimpleNamespace(version=reference.version),
                size=self.size,
            )

        @_contextmanager
        def open_read(self, ref, context=None):
            yield SizedStream(self.size)

    def cleanse_outcome(size):
        with patch.object(
            projection,
            "prepare_artifact",
            side_effect=RuntimeError("size accepted"),
        ):
            try:
                projection.cleanse_object(
                    reference,
                    "probe.bin",
                    "v1",
                    parser=None,
                    objects=Objects(size),
                    context=context,
                )
            except ValueError:
                return "rejected"
            except RuntimeError as error:
                if str(error) == "size accepted":
                    return "accepted"
        return "unexpected"

    actor = SimpleNamespace(user_id="user-1", tenant_id="tenant-1")

    def staged_outcome(size):
        authorization = MagicMock()
        authorization._one.return_value = {"knowledge_id": 1}
        journal = MagicMock()
        journal.find.return_value = {"state": "READY", "file_size": size}
        journal.bind.return_value = "bound"

        @_contextmanager
        def staging_port(*args, **kwargs):
            yield MagicMock()

        with (
            patch.object(
                staged_local_binding,
                "KnowledgeFileAuthorization",
                return_value=authorization,
            ),
            patch.object(
                staged_local_binding, "local_source_staging_port", staging_port
            ),
            patch.object(
                staged_local_binding, "LocalSourceStaging", return_value=journal
            ),
        ):
            try:
                result = staged_local_binding.prepare_staged_binding(
                    SimpleNamespace(),
                    {"path_or_url": "/probe/doc.bin"},
                    actor,
                    "probe-kb",
                    context,
                )
            except AppException as error:
                if error.error_code == ErrorCode.FILE_TOO_LARGE:
                    return "rejected"
                return "unexpected"
        return "accepted" if result == "bound" else "unexpected"

    limit_bytes = get_config_snapshot().get("MAX_KNOWLEDGE_FILE_SIZE_MB") * 1024 * 1024
    return {
        "knowledge_source_inspector_max_bytes": inspector_limit,
        "knowledge_content_read_limit_bytes": captured.get("limit"),
        "knowledge_content_read_closed": bool(captured.get("closed")),
        "knowledge_cleanse_above_limit": cleanse_outcome(limit_bytes + 1),
        "knowledge_staged_binding_at_limit": staged_outcome(limit_bytes),
        "knowledge_staged_binding_above_limit": staged_outcome(limit_bytes + 1),
    }


async def _config_probe():
    from contracts.errors.exceptions import AppException, TenantResourceLimitError
    from management.api.evaluation import set as evaluation_set
    from management.services.file.cleanse.execution import (
        _knowledge_file_limit_bytes as cleanse_dispatch_limit,
    )
    from management.services.a2a.http_client import A2AHttpClient
    from management.db.identity import user_tenant

    probes = _config_probe_state()
    session = _BusinessSession()
    tenant_limit = None
    try:
        user_tenant._validate_user_tenant_limit(session, "tenant-1", "USER")
    except TenantResourceLimitError as error:
        tenant_limit = error.limit

    upload = {}
    try:
        evaluation_set._validate_evaluation_set_file_size(
            b"x" * (1024 * 1024 + 1), "set.xlsx"
        )
    except AppException as error:
        upload = error.details
    pipeline = probes["memory"].pipeline
    automation = probes["automation"]._scheduler.config
    dreaming = probes["dreaming"]._scheduler.config
    from management.thread_management import config_thread_manager

    lanes = {lane.name: lane for lane in config_thread_manager.snapshot().lanes}
    (
        automation_default_timeout_seconds,
        automation_min_interval_seconds,
    ) = _automation_management_probe()
    (
        recency_half_life_days,
        dreaming_lease_deadline_seconds,
    ) = _dreaming_probe()
    (
        mcp_request_timeout_seconds,
        mcp_tool_timeout_seconds,
    ) = await _mcp_timeout_probe()
    (
        tag_document_projection_enabled,
        tag_projection_retry_attempted,
    ) = await _tag_projection_probe()
    (
        knowledge_file_limit_mb,
        knowledge_file_limit_bytes,
    ) = await _knowledge_upload_limit_probe()
    knowledge_quota = _knowledge_quota_probe()
    knowledge_file_limit = _knowledge_file_limit_probe()
    return {
        "tenant_limit": tenant_limit,
        "limit_mb": upload.get("limit_mb"),
        "limit_bytes": upload.get("limit_bytes"),
        "existing_count": session.scalar(None),
        "mcp_request_timeout_seconds": mcp_request_timeout_seconds,
        "mcp_tool_timeout_seconds": mcp_tool_timeout_seconds,
        "automation_poll_interval_seconds": automation.poll_interval_seconds,
        "automation_max_concurrency": automation.max_concurrency,
        "automation_lease_seconds": automation.lease_seconds,
        "automation_shutdown_grace_seconds": automation.shutdown_grace_seconds,
        "dreaming_poll_interval_seconds": dreaming.poll_interval_seconds,
        "dreaming_lease_seconds": dreaming.lease_seconds,
        "dreaming_max_concurrency": dreaming.max_concurrency,
        "dreaming_lease_deadline_seconds": dreaming_lease_deadline_seconds,
        "dreaming_lane_workers": lanes["dreaming"].max_workers,
        "dreaming_model_io_capacity": lanes["dreaming-model-io"].capacity,
        "automation_default_timeout_seconds": automation_default_timeout_seconds,
        "automation_min_interval_seconds": automation_min_interval_seconds,
        "recency_half_life_days": recency_half_life_days,
        "hide_home_page": _visibility_probe(),
        "tag_document_projection_enabled": tag_document_projection_enabled,
        "tag_projection_retry_attempted": tag_projection_retry_attempted,
        "mmr_lambda": pipeline._mmr.mmr_lambda,
        "mmr_candidate_top_k": pipeline._mmr.mmr_candidate_top_k,
        "mmr_final_top_k": pipeline._mmr.mmr_final_k,
        "mmr_duplicate_threshold": pipeline._mmr.mmr_duplicate_threshold,
        "memory_token_budget": pipeline._budget.token_budget,
        "mmr_selected_ids": _mmr_probe(pipeline),
        "a2a_timeout_seconds": A2AHttpClient().timeout.total,
        "knowledge_file_limit_mb": knowledge_file_limit_mb,
        "knowledge_file_limit_bytes": knowledge_file_limit_bytes,
        "knowledge_cleanse_dispatch_limit_bytes": cleanse_dispatch_limit(),
        **knowledge_quota,
        **knowledge_file_limit,
    }


async def _northbound_probe():
    from contracts.errors.exceptions import AppException
    from management.db.conversation import repository
    from management.services.northbound import service as northbound
    from infrastructure.redis.run_state import runtime_state_service

    session = _BusinessSession()
    try:
        repository._enforce_user_conversation_limit(session, "user-1")
    except AppException as error:
        details = error.details
    else:
        details = {}
    key = f"system-config-northbound-{os.getpid()}-{int(asyncio.get_running_loop().time() * 1_000_000)}"
    await northbound.idempotency_start(key)
    try:
        idempotency_ttl_seconds = runtime_state_service.client.ttl(
            runtime_state_service._idempotency_key(key)
        )
    finally:
        await northbound.idempotency_end(key)
    return {
        "conversation_limit": details.get("limit"),
        "existing_count": details.get("current_count"),
        "idempotency_ttl_seconds": idempotency_ttl_seconds,
    }


async def _runtime_probe():
    from datetime import datetime, timezone

    from contracts.agent.automation import ScheduleTrigger
    from contracts.errors.exceptions import AutomationScheduleInvalidError
    from infrastructure.system_configuration.runtime import get_config_snapshot
    from nexent.core.agents.orchestration.builtin_tools import build_parallel_executor_tool_config
    from nexent.core.tools.parallel_executor import ParallelExecutorTool
    from nexent.scheduler import ScheduleMode, ScheduleRuleType
    from runtime.agentos.automation import completion as automation_completion
    from runtime.agentos.memory import preparation as memory_preparation
    from runtime.agentos.northbound import preparation as northbound_preparation
    from runtime.knowledge_base.ingestion.worker import KnowledgeUploadWorker

    parallel_config = build_parallel_executor_tool_config(
        get_config_snapshot().get("RUNTIME_PARALLEL_EXECUTOR_TIMEOUT_SECONDS")
    )
    parallel_tool = ParallelExecutorTool(**parallel_config.params)
    pipeline = memory_preparation._retrieval_pipeline()
    trigger = ScheduleTrigger(
        mode=ScheduleMode.RECURRING,
        rule_type=ScheduleRuleType.INTERVAL,
        start_at=datetime.now(timezone.utc),
        interval_seconds=1,
    )
    try:
        from tools.automation.schedule import validate_schedule_policy

        validate_schedule_policy(trigger, datetime.now(timezone.utc))
    except AutomationScheduleInvalidError as error:
        minimum_interval_seconds = error.details["min_interval_seconds"]
    else:
        minimum_interval_seconds = None
    key = f"system-config-runtime-{os.getpid()}-{int(asyncio.get_running_loop().time() * 1_000_000)}"
    await northbound_preparation._reserve(key)
    try:
        northbound_ttl_seconds = northbound_preparation.runtime_state_service.client.ttl(
            northbound_preparation.runtime_state_service._idempotency_key(key)
        )
    finally:
        await northbound_preparation.runtime_state_service.release_idempotency_async(
            key
        )
    knowledge_artifact_bytes, knowledge_source_bytes = KnowledgeUploadWorker(
        None, None
    )._size_limits()
    explicit_artifact_bytes, explicit_source_bytes = KnowledgeUploadWorker(
        None, None, max_artifact_bytes=123, max_source_bytes=456
    )._size_limits()
    return {
        "parallel_timeout_seconds": parallel_tool.default_timeout_seconds,
        "automation_default_timeout_seconds": automation_completion._timeout_seconds(
            {}
        ),
        "automation_min_interval_seconds": minimum_interval_seconds,
        "northbound_ttl_seconds": northbound_ttl_seconds,
        "mmr_lambda": pipeline._mmr.mmr_lambda,
        "mmr_candidate_top_k": pipeline._mmr.mmr_candidate_top_k,
        "mmr_final_top_k": pipeline._mmr.mmr_final_k,
        "mmr_duplicate_threshold": pipeline._mmr.mmr_duplicate_threshold,
        "memory_token_budget": pipeline._budget.token_budget,
        "mmr_selected_ids": _mmr_probe(pipeline),
        "knowledge_upload_artifact_limit_bytes": knowledge_artifact_bytes,
        "knowledge_upload_source_limit_bytes": knowledge_source_bytes,
        "knowledge_upload_explicit_limits": [
            explicit_artifact_bytes,
            explicit_source_bytes,
        ],
    }


async def _business_probe(service):
    if service == "config":
        return await _config_probe()
    if service == "northbound":
        return await _northbound_probe()
    return await _runtime_probe()


def _emit(message):
    sys.stdout.write(json.dumps(message) + "\n")
    sys.stdout.flush()


async def _run(service):
    import infrastructure.system_configuration.runtime as runtime_module

    engine = create_engine(
        os.environ["NEXENT_SYSTEM_CONFIG_TEST_DATABASE_URL"],
        hide_parameters=True,
        pool_pre_ping=True,
    )
    repository = SystemConfigurationRepository()

    async def load_values():
        with Session(engine) as session:
            return repository.load_snapshot(session, read_only=True).values

    def redis_factory():
        return redis.asyncio.Redis.from_url(
            os.environ["NEXENT_SYSTEM_CONFIG_TEST_REDIS_URL"],
            decode_responses=True,
            socket_connect_timeout=0.2,
            socket_timeout=0.5,
        )

    runtime = SystemConfigurationRuntime(
        loader=load_values,
        redis_factory=redis_factory,
        normal_interval=0.05,
        disconnected_interval=0.02,
    )
    runtime_module._process_runtime = runtime
    await runtime.start()
    try:
        _emit(
            {
                "type": "ready",
                "service": service,
                "pid": os.getpid(),
                "values": runtime.get_snapshot().to_dict(),
            }
        )
        loop = asyncio.get_running_loop()
        while True:
            line = await loop.run_in_executor(None, sys.stdin.readline)
            if not line:
                break
            command = json.loads(line)
            if command["type"] == "stop":
                _emit({"type": "stopped"})
                break
            if command["type"] == "snapshot":
                _emit({"type": "snapshot", "values": runtime.get_snapshot().to_dict()})
            elif command["type"] == "business":
                _emit({"type": "business", "values": await _business_probe(service)})
    finally:
        await runtime.stop()
        runtime_module._process_runtime = None
        engine.dispose()


def main():
    service = sys.argv[1]
    try:
        asyncio.run(_run(service))
    except Exception as error:
        _emit({"type": "error", "message": f"{type(error).__name__}: {error}"})
        raise


if __name__ == "__main__":
    main()
