# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Ontology rule proxy operations."""

from __future__ import annotations

from http import HTTPStatus
from typing import Any

from contracts.errors.exceptions import AppException
from ext_components.aidp.services.aidp_ontology_common import (
    _domain_id_value,
    _get_ontology_path,
    _list_envelope,
    _ontology_request,
)


def list_ontology_rules_impl(
    server_url: str,
    api_key: str,
    domain_id: str,
    *,
    page: int = 1,
    size: int = 20,
    enabled_only: bool = False,
    tenant_id: str | None = None,
) -> dict[str, Any]:
    params: dict[str, Any] = {"page": page, "size": size}
    if enabled_only:
        params["enabled_only"] = "true"
    payload = _ontology_request(
        server_url,
        api_key,
        "GET",
        f"{_get_ontology_path(tenant_id)}/{_domain_id_value(domain_id)}/Rules",
        operation="list-ontology-rules",
        params=params,
    )
    return _list_envelope(payload, page=page, page_size=size)


def count_ontology_rules_impl(
    server_url: str,
    api_key: str,
    domain_id: str,
    *,
    tenant_id: str | None = None,
) -> int:
    payload = _ontology_request(
        server_url,
        api_key,
        "GET",
        f"{_get_ontology_path(tenant_id)}/{_domain_id_value(domain_id)}/Rules/Count",
        operation="count-ontology-rules",
    )
    return payload["count"]


def get_ontology_rule_impl(
    server_url: str,
    api_key: str,
    domain_id: str,
    rule_id: str,
    *,
    tenant_id: str | None = None,
) -> dict[str, Any]:
    return _ontology_request(
        server_url,
        api_key,
        "GET",
        f"{_get_ontology_path(tenant_id)}/{_domain_id_value(domain_id)}/Rules/{rule_id}",
        operation="get-ontology-rule",
    )


def create_ontology_rule_impl(
    server_url: str,
    api_key: str,
    domain_id: str,
    body: dict[str, Any],
    *,
    tenant_id: str | None = None,
) -> dict[str, Any]:
    return _ontology_request(
        server_url,
        api_key,
        "PUT",
        f"{_get_ontology_path(tenant_id)}/{_domain_id_value(domain_id)}/Rules",
        operation="create-ontology-rule",
        json_body=body,
        retry=False,
    )


def update_ontology_rule_impl(
    server_url: str,
    api_key: str,
    domain_id: str,
    rule_id: str,
    body: dict[str, Any],
    *,
    tenant_id: str | None = None,
) -> dict[str, Any]:
    return _ontology_request(
        server_url,
        api_key,
        "PATCH",
        f"{_get_ontology_path(tenant_id)}/{_domain_id_value(domain_id)}/Rules/{rule_id}",
        operation="update-ontology-rule",
        json_body=body,
    )


def delete_ontology_rule_impl(
    server_url: str,
    api_key: str,
    domain_id: str,
    rule_id: str,
    *,
    tenant_id: str | None = None,
) -> bool:
    try:
        _ontology_request(
            server_url,
            api_key,
            "DELETE",
            f"{_get_ontology_path(tenant_id)}/{_domain_id_value(domain_id)}/Rules/{rule_id}",
            operation="delete-ontology-rule",
        )
        return True
    except AppException as error:
        upstream_status = (error.details or {}).get("upstream_status")
        if upstream_status == HTTPStatus.NOT_FOUND:
            return True
        raise
