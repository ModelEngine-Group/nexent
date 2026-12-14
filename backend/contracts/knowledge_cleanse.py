# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Management-local KB cleansing context, separate from Runtime run callbacks."""

import json
import re
from uuid import NAMESPACE_URL, uuid5

from contracts.agentos_knowledge import (
    CleanseResult,
    FileCleanseLookup,
    FileCleanseRequest,
    FileCleanseState,
    KnowledgeCleanseLookup,
    KnowledgeFileReference,
    ObjectReference,
    cleanse_output_prefix,
)
from pydantic import Field, model_serializer

CLEANSE_QUEUE_NAMESPACE = "management-file-cleanse"
CLEANSE_DISPATCH_DATASET = "knowledge_cleanse_dispatch"
CLEANSE_HANDLER = "file.cleanse"


class KnowledgeCleanseRequest(KnowledgeFileReference):
    knowledge_id: int = Field(gt=0, le=2**31 - 1)
    file_version: int = Field(ge=0, le=2**31 - 1)
    source: ObjectReference
    filename: str = Field(min_length=1, max_length=1024)
    idempotency_key: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")
    extract_images: bool = False

    @model_serializer(mode="wrap")
    def serialize_request(self, handler):
        values = handler(self)
        if not self.extract_images:
            values.pop("extract_images", None)
        return values


class KnowledgeCleanseState(KnowledgeCleanseLookup, CleanseResult):
    execution_ended: bool | None = Field(default=None, strict=True)
    reconcile_required: bool | None = Field(default=None, strict=True)
    artifact_ownership_known: bool | None = Field(default=None, strict=True)


def cleanse_lookup(row, request):
    """Derive an output owner only from the matching admitted request and row."""
    try:
        if parse_cleanse_request(row) != request:
            raise ValueError('Cleansing request does not match its admission snapshot')
    except (KeyError, TypeError) as error:
        raise ValueError('Invalid cleansing admission snapshot') from error
    if isinstance(request, FileCleanseRequest):
        fields = ('run_id',)
        schema = FileCleanseLookup
    elif isinstance(request, KnowledgeCleanseRequest):
        fields = ('knowledge_id', 'file_id', 'file_version')
        schema = KnowledgeCleanseLookup
    else:
        raise TypeError('Expected a typed cleansing request')
    if any(row[name] != getattr(request, name) for name in fields):
        raise ValueError('Cleansing output owner does not match the admitted request')
    return schema.model_validate({name: row[name] for name in (*fields, 'job_id')})


def knowledge_artifact_prefix(reference, artifact, *, job_id=None):
    """Resolve the authorized layout; shared historical references remain read-only."""
    if not isinstance(reference, KnowledgeFileReference) or not isinstance(artifact, ObjectReference):
        raise TypeError('Expected a knowledge reference and pinned artifact')
    if artifact.key.startswith('artifacts/'):
        return ''
    start = f'knowledge-cleanse/{reference.knowledge_id}/{reference.file_id}/{reference.file_version}/'
    match = re.fullmatch(re.escape(start) + r'([0-9a-f]{32})/artifacts/[0-9a-f]{64}/' + re.escape(artifact.sha256) + r'\.json', artifact.key)
    if match is None:
        raise ValueError('Artifact directory does not match its knowledge owner')
    if job_id is not None and match[1] != job_id:
        raise ValueError('Artifact directory does not match its admitted job')
    return start + match[1] + '/'


def cleanse_job_id(request, tenant_id, user_id):
    """Preserve run and KB job identities while making lost responses queryable."""
    if not isinstance(request, (FileCleanseRequest, KnowledgeCleanseRequest)):
        raise TypeError("Expected a cleansing request")
    if any(not isinstance(value, str) or not value for value in (tenant_id, user_id)):
        raise ValueError("Expected trusted tenant and actor identities")
    scope = request.run_id if isinstance(request, FileCleanseRequest) else [
        "knowledge", request.knowledge_id, request.file_id, request.file_version,
    ]
    return uuid5(NAMESPACE_URL, json.dumps([
        tenant_id, user_id, scope, request.idempotency_key,
    ], separators=(",", ":"))).hex


def parse_cleanse_request(row):
    if row["scope_kind"] == "run":
        request = FileCleanseRequest.model_validate(row["request_payload"])
        fields = ("run_id",)
    elif row["scope_kind"] == "knowledge":
        request = KnowledgeCleanseRequest.model_validate(row["request_payload"])
        fields = ("knowledge_id", "file_id", "file_version")
    else:
        raise ValueError("Unsupported cleansing scope")
    if any(getattr(request, name) != row[name] for name in fields):
        raise ValueError("Cleansing snapshot does not match its authorization scope")
    return request


def cleanse_state(row):
    result = {
        "job_id": row["job_id"],
        "status": row["status"],
        "artifact": ObjectReference.model_validate(row["artifact"])
        if row["artifact"]
        else None,
        "error_code": row["error_code"],
    }
    if row["scope_kind"] == "run":
        return FileCleanseState(run_id=row["run_id"], **result)
    if row["scope_kind"] == "knowledge":
        lookup = KnowledgeCleanseLookup(knowledge_id=row['knowledge_id'], file_id=row['file_id'],
                                        file_version=row['file_version'], job_id=row['job_id'])
        tracked = row.get('artifact_prefix') == cleanse_output_prefix(lookup) or (
            row.get('execution_ended') is True and row.get('reconcile_required') is False
            and row.get('attempt_id') is None and row.get('owner_id') is None and row.get('artifact') is None)
        return KnowledgeCleanseState(
            knowledge_id=row["knowledge_id"],
            file_id=row["file_id"],
            file_version=row["file_version"],
            execution_ended=row.get('execution_ended'),
            reconcile_required=row.get('reconcile_required'),
            artifact_ownership_known=tracked,
            **result,
        )
    raise ValueError("Unsupported cleansing scope")
