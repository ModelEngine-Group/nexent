# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Ontology domain, entity and relation routes."""

from __future__ import annotations

import asyncio
import logging
from http import HTTPStatus
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Path, Query, Request
from fastapi.responses import JSONResponse
from nexent.core.concurrency import run_blocking

from contracts.errors.exceptions import AppException
from ext_components.aidp.apps.aidp_mgmt_common import _auth, _credentials
from ext_components.aidp.apps.aidp_ontology_common import (
    _add_entity_relation,
    _binding_count,
    _domain_summary,
    _enrich_entity_rows,
    _entity_summary,
    _optional_count,
    _remove_entity_relation,
)
from ext_components.aidp.apps.aidp_ontology_models import (
    OntologyDomainRequest,
    OntologyDomainUpdateRequest,
    OntologyEntityCreateRequest,
    OntologyEntityUpdateRequest,
    OntologyRelationRequest,
)
from ext_components.aidp.apps.aidp_ontology_validation import (
    _bad_request,
    _domain_id_path,
    _require_ontology_manager,
)
from ext_components.aidp.services.aidp_ontology_binding_service import (
    list_ontology_bindings_impl,
)
from ext_components.aidp.services.aidp_ontology_domain_service import (
    create_ontology_domain_impl,
    create_ontology_entity_impl,
    create_ontology_relation_impl,
    delete_ontology_domain_impl,
    delete_ontology_entity_impl,
    delete_ontology_relation_impl,
    get_ontology_domain_impl,
    get_ontology_entity_impl,
    list_ontology_domains_impl,
    list_ontology_entities_impl,
    list_ontology_relations_impl,
    update_ontology_domain_impl,
    update_ontology_entity_impl,
)
from ext_components.aidp.services.aidp_ontology_metadata_service import (
    list_ontology_metadata_fields_impl,
)


logger = logging.getLogger("aidp_ontology_domain_routes")
aidp_ontology_domain_router = APIRouter()

# Public reason code for a successful entity create whose relation writeback
# failed. The exception text stays in the server log.
ENTITY_RELATION_WRITEBACK_FAILED = "ENTITY_RELATION_WRITEBACK_FAILED"


@aidp_ontology_domain_router.get("/domains")
async def list_ontology_domains(
    request: Request,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
    search: Annotated[str | None, Query(max_length=128)] = None,
) -> JSONResponse:
    await _auth(request)
    server_url, api_key = _credentials()
    envelope = await run_blocking(
        "aidp-ontology-domain-list",
        list_ontology_domains_impl,
        server_url,
        api_key,
        page=page,
        page_size=page_size,
        search=search,
        lane="control-io",
        owner="config",
    )
    domains = envelope["value"]
    if domains:
        # AIDP has no all-bindings endpoint; resolve the trusted count per
        # visible domain. Failures degrade that one row to "—" instead of
        # blocking the page.
        server_url, api_key = _credentials()
        semaphore = asyncio.Semaphore(5)

        async def load_count(item: dict[str, Any]) -> int | None:
            raw_id = item.get("od_id") or item.get("domain_id") or item.get("id")
            if raw_id is None:
                return None
            async with semaphore:
                try:
                    rows = await run_blocking(
                        "aidp-ontology-binding-count-row",
                        list_ontology_bindings_impl,
                        server_url,
                        api_key,
                        domain_id=str(raw_id),
                        lane="control-io",
                        owner="config",
                    )
                    return len(rows)
                except AppException as error:
                    logger.warning(
                        "AIDP binding count unavailable for domain %s: %s",
                        raw_id,
                        error,
                    )
                    return None

        counts = await asyncio.gather(*(load_count(item) for item in domains))
        envelope["value"] = [
            _domain_summary(item, count) for item, count in zip(domains, counts)
        ]
    else:
        envelope["value"] = []
    return JSONResponse(status_code=HTTPStatus.OK, content=envelope)


@aidp_ontology_domain_router.post("/domains")
async def create_ontology_domain(
    request: Request,
    body: OntologyDomainRequest,
) -> JSONResponse:
    user_id, tenant_id = await _auth(request)
    _require_ontology_manager(user_id, tenant_id)
    server_url, api_key = _credentials()
    result = await run_blocking(
        "aidp-ontology-domain-create",
        create_ontology_domain_impl,
        server_url,
        api_key,
        {"name": body.name, "description": body.description},
        lane="control-io",
        owner="config",
    )
    return JSONResponse(status_code=HTTPStatus.OK, content=_domain_summary(result, 0))


@aidp_ontology_domain_router.get("/domains/{domain_id}")
async def get_ontology_domain(
    request: Request,
    domain_id: Annotated[str, _domain_id_path()],
) -> JSONResponse:
    await _auth(request)
    server_url, api_key = _credentials()

    async def load_entity_count() -> int | None:
        try:
            envelope = await run_blocking(
                "aidp-ontology-domain-entity-count",
                list_ontology_entities_impl,
                server_url,
                api_key,
                domain_id,
                page=1,
                page_size=1,
                lane="control-io",
                owner="config",
            )
            return _optional_count(envelope.get("total_count"))
        except AppException as error:
            logger.warning("AIDP entity count unavailable for %s: %s", domain_id, error)
            return None

    async def load_metadata_count() -> int | None:
        try:
            envelope = await run_blocking(
                "aidp-ontology-domain-metadata-count",
                list_ontology_metadata_fields_impl,
                server_url,
                api_key,
                domain_id,
                page=1,
                page_size=1,
                lane="control-io",
                owner="config",
            )
            return _optional_count(envelope.get("total_count"))
        except AppException as error:
            logger.warning(
                "AIDP metadata count unavailable for %s: %s", domain_id, error
            )
            return None

    result, count, entity_count, metadata_count = await asyncio.gather(
        run_blocking(
            "aidp-ontology-domain-get",
            get_ontology_domain_impl,
            server_url,
            api_key,
            domain_id,
            lane="control-io",
            owner="config",
        ),
        _binding_count(domain_id),
        load_entity_count(),
        load_metadata_count(),
    )
    summary = _domain_summary(result, count)
    # The single-domain GET has no counts; fill them best-effort from list
    # totals so the detail header can show real numbers instead of "—".
    summary["metadata_count"] = metadata_count
    summary["entity_count"] = entity_count
    return JSONResponse(status_code=HTTPStatus.OK, content=summary)


@aidp_ontology_domain_router.patch("/domains/{domain_id}")
async def update_ontology_domain(
    request: Request,
    domain_id: Annotated[str, _domain_id_path()],
    body: OntologyDomainUpdateRequest,
) -> JSONResponse:
    user_id, tenant_id = await _auth(request)
    _require_ontology_manager(user_id, tenant_id)
    payload = body.model_dump(exclude_none=True)
    server_url, api_key = _credentials()
    result = await run_blocking(
        "aidp-ontology-domain-update",
        update_ontology_domain_impl,
        server_url,
        api_key,
        domain_id,
        payload,
        lane="control-io",
        owner="config",
    )
    count = await _binding_count(domain_id)
    return JSONResponse(
        status_code=HTTPStatus.OK, content=_domain_summary(result, count)
    )


@aidp_ontology_domain_router.delete("/domains/{domain_id}")
async def delete_ontology_domain(
    request: Request,
    domain_id: Annotated[str, _domain_id_path()],
) -> JSONResponse:
    user_id, tenant_id = await _auth(request)
    _require_ontology_manager(user_id, tenant_id)
    server_url, api_key = _credentials()
    success = await run_blocking(
        "aidp-ontology-domain-delete",
        delete_ontology_domain_impl,
        server_url,
        api_key,
        domain_id,
        lane="control-io",
        owner="config",
    )
    return JSONResponse(status_code=HTTPStatus.OK, content={"success": success})


@aidp_ontology_domain_router.get("/domains/{domain_id}/entities")
async def list_ontology_entities(
    request: Request,
    domain_id: Annotated[str, _domain_id_path()],
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
    size: Annotated[int | None, Query(ge=1, le=100)] = None,
    keyword: Annotated[str | None, Query(max_length=128)] = None,
    kind: Annotated[Literal["type", "entity"] | None, Query()] = None,
) -> JSONResponse:
    await _auth(request)
    server_url, api_key = _credentials()
    page_size = size or page_size
    envelope = await run_blocking(
        "aidp-ontology-entity-list",
        list_ontology_entities_impl,
        server_url,
        api_key,
        domain_id,
        page=page,
        page_size=page_size,
        keyword=keyword,
        kind=kind,
        lane="control-io",
        owner="config",
    )
    envelope["value"] = [_entity_summary(item) for item in envelope["value"]]
    return JSONResponse(status_code=HTTPStatus.OK, content=envelope)


@aidp_ontology_domain_router.post("/domains/{domain_id}/entities")
async def create_ontology_entity(
    request: Request,
    domain_id: Annotated[str, _domain_id_path()],
    body: OntologyEntityCreateRequest,
) -> JSONResponse:
    user_id, tenant_id = await _auth(request)
    _require_ontology_manager(user_id, tenant_id)
    server_url, api_key = _credentials()

    payload: dict[str, Any] = {
        "kind": body.kind,
        "api_name": body.api_name,
        "display_name": (body.display_name or "").strip() or body.api_name,
        "description": body.description or "",
        "properties": [
            {
                "api_name": item.api_name,
                "display_name": item.display_name or item.api_name,
                "data_type": item.data_type or "string",
                "value": item.value if item.value is not None else "",
                **({"range": item.range} if item.range else {}),
            }
            for item in body.properties
        ],
    }

    parent_ids = [str(item) for item in body.parent_entities]
    child_ids = [str(item) for item in body.child_entities]
    synonym_ids = [str(item) for item in body.synonym_entities]

    result = await run_blocking(
        "aidp-ontology-entity-create",
        create_ontology_entity_impl,
        server_url,
        api_key,
        domain_id,
        payload,
        lane="control-io",
        owner="config",
    )
    entity_id = result.get("entity_id") or result.get("id") or result.get("type_id")
    # Relations are written explicitly for every kind of edge so create and
    # edit share one contract and relation display_name is never empty. A
    # failed writeback must not hide the fact that the entity itself exists.
    relation_error: str | None = None
    if entity_id is not None:
        entity_id_value = str(entity_id)
        additions = [
            ("is-a", entity_id_value, parent_id) for parent_id in parent_ids
        ] + [
            ("is-a", child_id, entity_id_value) for child_id in child_ids
        ] + [
            ("is", entity_id_value, synonym_id) for synonym_id in synonym_ids
        ]
        if additions:
            try:
                for relation, source_id, object_id in additions:
                    await _add_entity_relation(
                        server_url,
                        api_key,
                        domain_id,
                        relation,
                        source_id,
                        object_id,
                    )
            except Exception as exc:  # noqa: BLE001 - surface a partial success
                logger.warning(
                    "AIDP relation writeback failed for entity %s: %s",
                    entity_id,
                    exc,
                )
                relation_error = ENTITY_RELATION_WRITEBACK_FAILED
    summary = _entity_summary(
        result,
        entity_id=str(entity_id) if entity_id is not None else None,
        kind=body.kind,
    )
    summary["relation_error"] = relation_error
    return JSONResponse(status_code=HTTPStatus.OK, content=summary)


@aidp_ontology_domain_router.get("/domains/{domain_id}/entities/{entity_id}")
async def get_ontology_entity(
    request: Request,
    domain_id: Annotated[str, _domain_id_path()],
    entity_id: Annotated[str, Path(..., min_length=1, max_length=64)],
) -> JSONResponse:
    await _auth(request)
    server_url, api_key = _credentials()
    result = await run_blocking(
        "aidp-ontology-entity-get",
        get_ontology_entity_impl,
        server_url,
        api_key,
        domain_id,
        entity_id,
        lane="control-io",
        owner="config",
    )
    row = dict(result)
    row["entity_id"] = entity_id
    enriched = await _enrich_entity_rows(
        server_url,
        api_key,
        domain_id,
        [row],
        "entity",
        detail_by_id={str(entity_id): result},
    )
    return JSONResponse(
        status_code=HTTPStatus.OK,
        content=_entity_summary(enriched[0], entity_id=entity_id),
    )


@aidp_ontology_domain_router.patch("/domains/{domain_id}/entities/{entity_id}")
async def update_ontology_entity(
    request: Request,
    domain_id: Annotated[str, _domain_id_path()],
    entity_id: Annotated[str, Path(..., min_length=1, max_length=64)],
    body: OntologyEntityUpdateRequest,
) -> JSONResponse:
    user_id, tenant_id = await _auth(request)
    _require_ontology_manager(user_id, tenant_id)
    payload = body.model_dump(
        exclude_none=True,
        exclude={"relation_additions", "removed_relation_ids"},
    )
    if "properties" in payload:
        payload["properties"] = [
            {
                "api_name": item.get("api_name"),
                "display_name": item.get("display_name") or item.get("api_name"),
                "data_type": item.get("data_type") or "string",
                "value": item.get("value") if item.get("value") is not None else "",
                **({"range": item.get("range")} if item.get("range") else {}),
            }
            for item in payload["properties"]
        ]
    server_url, api_key = _credentials()
    if payload:
        result = await run_blocking(
            "aidp-ontology-entity-update",
            update_ontology_entity_impl,
            server_url,
            api_key,
            domain_id,
            entity_id,
            payload,
            lane="control-io",
            owner="config",
        )
    else:
        result = await run_blocking(
            "aidp-ontology-entity-get",
            get_ontology_entity_impl,
            server_url,
            api_key,
            domain_id,
            entity_id,
            lane="control-io",
            owner="config",
        )
    # The caller already computed the delta from the detail response; apply
    # it directly instead of reading Relations back to diff. A failed relation
    # write leaves the entity fields saved, so report a partial success.
    relation_error: str | None = None
    try:
        for addition in body.relation_additions:
            await _add_entity_relation(
                server_url,
                api_key,
                domain_id,
                addition.relation,
                addition.source_id,
                addition.object_id,
            )
        for relation_id in body.removed_relation_ids:
            await _remove_entity_relation(
                server_url,
                api_key,
                domain_id,
                relation_id,
            )
    except Exception as exc:  # noqa: BLE001 - surface a partial success
        logger.warning(
            "AIDP relation writeback failed for entity %s: %s",
            entity_id,
            exc,
        )
        relation_error = ENTITY_RELATION_WRITEBACK_FAILED
    summary = _entity_summary(result, entity_id=entity_id)
    summary["relation_error"] = relation_error
    return JSONResponse(status_code=HTTPStatus.OK, content=summary)


@aidp_ontology_domain_router.delete("/domains/{domain_id}/entities/{entity_id}")
async def delete_ontology_entity(
    request: Request,
    domain_id: Annotated[str, _domain_id_path()],
    entity_id: Annotated[str, Path(..., min_length=1, max_length=64)],
    kind: Annotated[Literal["type", "entity"] | None, Query()] = None,
) -> JSONResponse:
    user_id, tenant_id = await _auth(request)
    _require_ontology_manager(user_id, tenant_id)
    server_url, api_key = _credentials()
    success = await run_blocking(
        "aidp-ontology-entity-delete",
        delete_ontology_entity_impl,
        server_url,
        api_key,
        domain_id,
        entity_id,
        kind=kind,
        lane="control-io",
        owner="config",
    )
    return JSONResponse(status_code=HTTPStatus.OK, content={"success": success})


@aidp_ontology_domain_router.get("/domains/{domain_id}/relations")
async def list_ontology_relations(
    request: Request,
    domain_id: Annotated[str, _domain_id_path()],
    page: Annotated[int, Query(ge=1)] = 1,
    # AIDP rejects Relations size > 100 with a 422 before pagination starts.
    size: Annotated[int, Query(ge=1, le=100)] = 100,
    relation_type: Annotated[Literal["is", "is-a"] | None, Query()] = None,
) -> JSONResponse:
    await _auth(request)
    server_url, api_key = _credentials()
    envelope = await run_blocking(
        "aidp-ontology-relation-list",
        list_ontology_relations_impl,
        server_url,
        api_key,
        domain_id,
        page=page,
        size=size,
        relation_type=relation_type,
        lane="control-io",
        owner="config",
    )
    return JSONResponse(status_code=HTTPStatus.OK, content=envelope)


@aidp_ontology_domain_router.put("/domains/{domain_id}/relations")
async def create_ontology_relation(
    request: Request,
    domain_id: Annotated[str, _domain_id_path()],
    body: OntologyRelationRequest,
) -> JSONResponse:
    user_id, tenant_id = await _auth(request)
    _require_ontology_manager(user_id, tenant_id)
    server_url, api_key = _credentials()
    result = await run_blocking(
        "aidp-ontology-relation-create",
        create_ontology_relation_impl,
        server_url,
        api_key,
        domain_id,
        {
            "api_name": body.api_name,
            "display_name": body.display_name,
            "source_kind": body.source_kind,
            "source_id": int(body.source_id),
            "object_kind": body.object_kind,
            "object_id": int(body.object_id),
        },
        lane="control-io",
        owner="config",
    )
    relation_id = result.get("relation_id") or result.get("id")
    return JSONResponse(
        status_code=HTTPStatus.OK,
        content={
            "relation_id": str(relation_id) if relation_id is not None else None,
            "message": result.get("message"),
        },
    )


@aidp_ontology_domain_router.delete("/domains/{domain_id}/relations/{relation_id}")
async def delete_ontology_relation(
    request: Request,
    domain_id: Annotated[str, _domain_id_path()],
    relation_id: Annotated[str, Path(..., min_length=1, max_length=64)],
) -> JSONResponse:
    user_id, tenant_id = await _auth(request)
    _require_ontology_manager(user_id, tenant_id)
    server_url, api_key = _credentials()
    success = await run_blocking(
        "aidp-ontology-relation-delete",
        delete_ontology_relation_impl,
        server_url,
        api_key,
        domain_id,
        relation_id,
        lane="control-io",
        owner="config",
    )
    return JSONResponse(status_code=HTTPStatus.OK, content={"success": success})
