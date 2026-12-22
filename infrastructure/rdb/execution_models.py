# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Read active model inputs for execution. No administrative operations or unscoped queries."""

from sqlalchemy import select

from contracts.constants.constants import DEFAULT_EXPECTED_CHUNK_SIZE, DEFAULT_MAXIMUM_CHUNK_SIZE
from infrastructure.rdb.client import get_db_session
from infrastructure.rdb.model_record import ModelRecord
from infrastructure.rdb.orm import as_dict


def _selection(tenant_id):
    if not isinstance(tenant_id, str) or not tenant_id.strip():
        raise ValueError("A tenant is required to resolve execution inputs")
    return select(ModelRecord).where(
        ModelRecord.tenant_id == tenant_id, ModelRecord.delete_flag == "N",
    )


def _chunk_defaults(record):
    if record.get("model_type") in {"embedding", "multi_embedding"}:
        if record.get("expected_chunk_size") is None:
            record["expected_chunk_size"] = DEFAULT_EXPECTED_CHUNK_SIZE
        if record.get("maximum_chunk_size") is None:
            record["maximum_chunk_size"] = DEFAULT_MAXIMUM_CHUNK_SIZE
    return record


def get_model_by_model_id(model_id, tenant_id):
    statement = _selection(tenant_id).where(ModelRecord.model_id == model_id)
    with get_db_session() as session:
        row = session.scalar(statement)
        return _chunk_defaults({c.name: getattr(row, c.name) for c in ModelRecord.__table__.c}) if row else None


def get_model_records(filters, tenant_id):
    statement = _selection(tenant_id)
    for key, value in (filters or {}).items():
        if key not in {"model_type", "display_name", "model_name", "model_factory"}:
            raise ValueError("Unsupported execution model selector")
        statement = statement.where(ModelRecord.__table__.c[key] == value)
    statement = statement.order_by(ModelRecord.create_time.desc(), ModelRecord.model_id.desc())
    with get_db_session() as session:
        return [_chunk_defaults(as_dict(row)) for row in session.scalars(statement)]


def get_resolved_model_record(model_id, tenant_id, *, registered_references):
    from contracts.errors.exceptions import ModelOutletValidationError
    from nexent.core.model_service.profiles.outlet_storage import decode_resolved_model_profile

    if type(model_id) is not int or not 0 < model_id < 2**31:
        raise ModelOutletValidationError()
    row = get_model_by_model_id(model_id, tenant_id)
    if row is None:
        return None
    return decode_resolved_model_profile(row, registered_references=registered_references, protected_paths=())
