# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Ontology Metadata definition operations."""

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


def list_ontology_metadata_fields_impl(
    server_url: str,
    api_key: str,
    domain_id: str,
    *,
    page: int = 1,
    page_size: int = 100,
    tenant_id: str | None = None,
) -> dict[str, Any]:
    payload = _ontology_request(
        server_url,
        api_key,
        "GET",
        f"{_get_ontology_path(tenant_id)}/{_domain_id_value(domain_id)}/Metadata",
        operation="list-ontology-metadata-fields",
        params={"page": page, "page_size": page_size},
    )
    return _list_envelope(payload, page=page, page_size=page_size)


def create_ontology_metadata_field_impl(
    server_url: str,
    api_key: str,
    domain_id: str,
    *,
    field_name: str,
    field_type: str,
    tenant_id: str | None = None,
) -> dict[str, Any]:
    return _ontology_request(
        server_url,
        api_key,
        "PUT",
        f"{_get_ontology_path(tenant_id)}/{_domain_id_value(domain_id)}/Metadata",
        operation="create-ontology-metadata-field",
        json_body={"fieldName": field_name, "fieldType": field_type},
        retry=False,
    )


def rename_ontology_metadata_field_impl(
    server_url: str,
    api_key: str,
    domain_id: str,
    *,
    metadata_id: str | int,
    new_field_name: str,
    tenant_id: str | None = None,
) -> dict[str, Any]:
    return _ontology_request(
        server_url,
        api_key,
        "PATCH",
        f"{_get_ontology_path(tenant_id)}/{_domain_id_value(domain_id)}/Metadata/{metadata_id}",
        operation="rename-ontology-metadata-field",
        json_body={"fieldName": new_field_name},
    )


def delete_ontology_metadata_field_impl(
    server_url: str,
    api_key: str,
    domain_id: str,
    metadata_id: str | int,
    *,
    tenant_id: str | None = None,
) -> dict[str, Any]:
    """Delete a definition, returning the raw upstream payload.

    AIDP may answer with a task receipt while it updates chunk metadata keys;
    the caller must distinguish that acknowledgment from completed deletion.
    """
    try:
        payload = _ontology_request(
            server_url,
            api_key,
            "DELETE",
            f"{_get_ontology_path(tenant_id)}/{_domain_id_value(domain_id)}/Metadata/{metadata_id}",
            operation="delete-ontology-metadata-field",
        )
        return payload if isinstance(payload, dict) else {}
    except AppException as error:
        upstream_status = (error.details or {}).get("upstream_status")
        if upstream_status == HTTPStatus.NOT_FOUND:
            return {}
        raise


def export_chunk_metadata_impl(
    server_url: str,
    api_key: str,
    domain_id: str,
    *,
    kds_id: int,
    chunk_id: int,
    tenant_id: str | None = None,
) -> dict[str, Any]:
    """Export one chunk's user metadata through the ontology domain.

    AIDP answers ``{od_id, kds_id, chunk_id, metadata_json}``; an empty
    ``metadata_json`` means the chunk carries no user metadata.
    """
    return _ontology_request(
        server_url,
        api_key,
        "POST",
        f"{_get_ontology_path(tenant_id)}/{_domain_id_value(domain_id)}/Metadata/MetadataExport",
        operation="export-chunk-metadata",
        json_body={"kds_id": kds_id, "chunk_id": chunk_id},
    )


def import_chunk_metadata_impl(
    server_url: str,
    api_key: str,
    domain_id: str,
    *,
    kds_id: int,
    metadata_json: dict[str, str | int | float | None],
    chunk_id_list: list[int],
    tenant_id: str | None = None,
) -> dict[str, Any]:
    """Write user metadata onto a batch of chunks through the ontology domain.

    AIDP validates field names against the domain's metadata definitions and
    reports per-chunk results (``chunk_results``) plus ``partial_failure``;
    the proxy forwards that shape unchanged.
    """
    return _ontology_request(
        server_url,
        api_key,
        "POST",
        f"{_get_ontology_path(tenant_id)}/{_domain_id_value(domain_id)}/Metadata/MetadataImport",
        operation="import-chunk-metadata",
        json_body={
            "kds_id": kds_id,
            "metadata_json": metadata_json,
            "chunk_id_list": list(chunk_id_list),
        },
    )


def batch_unbind_metadata_sync_impl(
    server_url: str,
    api_key: str,
    domain_id: str,
    *,
    metadata_ids: list[int],
    tenant_id: str | None = None,
) -> dict[str, Any]:
    """Run the synchronous domain-wide metadata unbind.

    Unlike the async variant this call answers with aggregate counts plus
    per-field results; unbinding clears chunk column values only and keeps
    the field definitions.
    """
    return _ontology_request(
        server_url,
        api_key,
        "POST",
        f"{_get_ontology_path(tenant_id)}/{_domain_id_value(domain_id)}/Metadata/BatchUnbind",
        operation="batch-unbind-metadata-sync",
        json_body={"metadata_id_list": list(metadata_ids)},
    )


def sync_ontology_tags_impl(
    server_url: str,
    api_key: str,
    *,
    kb_ids: list[int],
    tenant_id: str | None = None,
) -> dict[str, Any]:
    """Queue the domain-scoped auto-tagging task (``OntologyDomain/TagSync``).

    AIDP answers a bare ``{task_id, task_type:"ontology_auto_extract"}``
    snapshot; tags surface later on chunk reads.
    """
    return _ontology_request(
        server_url,
        api_key,
        "POST",
        f"{_get_ontology_path(tenant_id)}/TagSync",
        operation="sync-ontology-tags",
        json_body={"kb_ids": list(kb_ids)},
    )
