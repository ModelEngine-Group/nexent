# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

from sqlalchemy import or_, select

from contracts.constants.constants import MODEL_CONFIG_MAPPING
from infrastructure.rdb.client import get_db_session
from infrastructure.rdb.model_record import ModelRecord
from infrastructure.rdb.model_records import get_model_by_model_id, get_model_records
from infrastructure.rdb.orm import as_dict
from infrastructure.rdb.tenant_config_record import TenantConfig


def read_preparation_catalog(tenant_id: str, policy_keys: tuple[str, ...]) -> tuple[list[dict], dict, dict]:
    """Detach the LLM catalog, default binding and tenant policies before compiling a tree."""
    if not tenant_id:
        raise ValueError("A tenant is required for Agent model preparation")
    binding = MODEL_CONFIG_MAPPING["llm"]
    with get_db_session() as session:
        settings = dict(session.execute(select(TenantConfig.config_key, TenantConfig.config_value).where(
            TenantConfig.tenant_id == tenant_id, TenantConfig.delete_flag == "N",
            TenantConfig.config_key.in_((*policy_keys, binding)),
        )).all())
        try:
            default_id = int(settings.get(binding))
        except (TypeError, ValueError):
            default_id = None
        # A legacy default may have a different type and must not become a named LLM.
        selectable = ModelRecord.model_type == "llm"
        if default_id is not None:
            selectable = or_(selectable, ModelRecord.model_id == default_id)
        rows = session.scalars(select(ModelRecord).where(
            ModelRecord.tenant_id == tenant_id, ModelRecord.delete_flag == "N", selectable,
        ).order_by(ModelRecord.create_time.desc())).all()
        records = [as_dict(row) for row in rows]
    default = next((r for r in records if r["model_id"] == default_id), {})
    return [r for r in records if r["model_type"] == "llm"], default, settings


def get_bound_model(tenant_id: str, slot: str) -> dict | None:
    """Resolve a tenant model binding without importing Management."""
    if not tenant_id:
        return None
    with get_db_session() as session:
        model_id = session.scalar(
            select(TenantConfig.config_value).where(
                TenantConfig.tenant_id == tenant_id,
                TenantConfig.config_key == MODEL_CONFIG_MAPPING[slot],
                TenantConfig.delete_flag == "N",
            ).limit(1)
        )
    try:
        model_id = int(model_id)
    except (TypeError, ValueError):
        return None
    return get_model_by_model_id(model_id, tenant_id)


def find_named_rerank_record(tenant_id: str, model_name: str, *, read_models=get_model_records) -> dict | None:
    for model in read_models({"model_type": "rerank"}, tenant_id):
        repository = model.get("model_repo")
        qualified_name = f"{repository}/{model['model_name']}" if repository else model["model_name"]
        if qualified_name == model_name:
            return model
    return None
