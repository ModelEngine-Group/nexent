# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Resolved model outlet for controlled Jiuwen runtime tests."""

from nexent.core.model_service.profiles.composition import compose_provider_model_policy
from nexent.core.model_service.profiles.contracts import VersionedReference
from nexent.core.model_service.profiles.outlet_resolution import (
    construct_resolved_model_profile,
)
from nexent.core.model_service.profiles.resolved_profile import (
    ConnectionRules,
    ContextConfiguration,
    OutletConnection,
)
from nexent.core.model_service.profiles.resolver import load_profile_catalog
from nexent.core.model_service.registry import model_service_references


def profile_for(url, protocol, tenant_id="spike-tenant"):
    """Construct a real resolved profile using the upstream public catalog."""
    registry = dict(model_service_references())
    catalog = load_profile_catalog()
    bindings = {key: registry[key][0].model_dump() for key in (
        "protocol", "auth", "adapter", "code_converter", "native_converter",
    )}
    policy = compose_provider_model_policy(
        catalog, provider_key="alibaba-cn", request_model_id="qwen3.5-plus", model_profile_key=None,
        base_bindings=bindings, base_instruction=VersionedReference(ref="system_only_v1", version=1),
        registered_references=registry, submitted_values={"enable_thinking": False},
    )
    profile = construct_resolved_model_profile(
        policy, catalog, tenant_id=tenant_id, display_name="spike-outlet", model_type="llm",
        provider_id="alibaba", connection=OutletConnection(
            base_url=url + "/v1", ssl_verify=True, timeout_seconds=5, concurrency_limit=None,
            credential_ref={"kind": "model_record", "model_id": None},
        ), connection_rules=ConnectionRules(
            credential_kind="model_record", relative_path="/chat/completions", method="POST", headers={},
        ), context_configuration=ContextConfiguration(
            output_reserve_tokens=None, tokenizer_family=None, capacity_source="profile",
            capability_profile_version=None,
        ), registered_references=registry,
    )
    data = profile.model_dump()
    data["outlet_id"] = 7
    data["connection"]["credential_ref"]["model_id"] = 7
    if protocol != "native":
        data["capabilities"]["tools"]["status"] = "unsupported" if protocol == "text" else "unknown"
    return type(profile).model_validate(data)
