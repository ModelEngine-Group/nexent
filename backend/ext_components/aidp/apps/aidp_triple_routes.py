# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Knowledge-base triple lists, Excel transfers and batch changes."""

from __future__ import annotations

import logging
import time
from contextlib import contextmanager
from typing import Annotated, Literal

from fastapi import APIRouter, Request, UploadFile
from fastapi.responses import JSONResponse, Response
from nexent.core.concurrency import run_blocking
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from contracts.errors.codes import ErrorCode
from contracts.errors.exceptions import AppException
from ext_components.aidp.apps.aidp_mgmt_common import _auth, _credentials
from ext_components.aidp.services import aidp_graph_service as graph
from ext_components.aidp.services import aidp_permission_service as perms
from ext_components.aidp.services import aidp_triple_spreadsheet as spreadsheet


logger = logging.getLogger(__name__)
aidp_triple_router = APIRouter(prefix="/knowledge-bases/{kds_id}/graph")
Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
SheetGroup = Literal["terminology", "mappings"]
Batch = Field(min_length=1, max_length=graph.MAX_TRIPLES_PER_BATCH)


class TripleModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class GraphTripleQueryRequest(TripleModel):
    group: graph.TripleGroup
    page: int = Field(1, ge=1)
    page_size: int = Field(20, ge=1, le=graph.MAX_PAGE_LIMIT)


class GraphExportRequest(TripleModel):
    group: SheetGroup
    scope: Literal["template", "all", "rows"]
    language: Literal["zh", "en"] = "zh"
    items: list[dict] | None = Field(None, min_length=1, max_length=spreadsheet.MAX_EXPORT_ROWS)

    @model_validator(mode="after")
    def validate_scope(self):
        if (self.scope == "rows") != (self.items is not None):
            raise ValueError("Only row exports require items")
        return self


class Term(TripleModel):
    term: Text


class CodedTerm(Term):
    term_code: Text | None = None


class Alias(TripleModel):
    alias: Text


class TerminologyItem(TripleModel):
    source: Term
    relation: Text
    target: Term

    @model_validator(mode="after")
    def check_relation(self):
        if self.relation == "alias_of":
            raise ValueError("Use alias mapping actions for alias_of")
        if self.source.term == self.target.term:
            raise ValueError("A term cannot link to itself")
        return self


class AddTermItem(TerminologyItem):
    source: CodedTerm
    target: CodedTerm
    group_id: Text | None = None


class AddAliasItem(TripleModel):
    source: CodedTerm
    target: Alias
    group_id: Text | None = None

    @model_validator(mode="after")
    def check_alias(self):
        if self.source.term == self.target.alias:
            raise ValueError("An alias cannot equal its standard term")
        return self


class GraphAddTriplesRequest(TripleModel):
    type: Literal["terminology", "alias"]
    items: list[AddTermItem | AddAliasItem] = Batch
    is_import: bool = Field(False, strict=True)

    @model_validator(mode="after")
    def check_type(self):
        expected = AddTermItem if self.type == "terminology" else AddAliasItem
        if not all(isinstance(item, expected) for item in self.items):
            raise ValueError("All items must match the selected triple type")
        return self


class GraphDeleteTriplesRequest(TripleModel):
    items: list[TerminologyItem] = Batch


class GraphAliasItem(TripleModel):
    entity: Text
    standard: Text
    new_standard: Text | None = None


class GraphAliasMappingRequest(TripleModel):
    action: Literal["confirm", "reject", "edit"]
    items: list[GraphAliasItem] = Batch

    @model_validator(mode="after")
    def check_new_standard(self):
        if any((item.new_standard is not None) != (self.action == "edit") for item in self.items):
            raise ValueError("Only edits require a new standard term")
        return self


class GraphAliasMappingQueryRequest(TripleModel):
    keyword: Text
    page: int = Field(1, ge=1)
    page_size: int = Field(20, ge=1, le=graph.MAX_PAGE_LIMIT)


async def _authorize(request: Request, kds_id: str, required: str) -> None:
    user_id, tenant_id = await _auth(request)
    await run_blocking(
        "aidp-triples-permission", perms.require_permission, kds_id, user_id, tenant_id,
        required=required, lane="control-io", owner="config",
    )


@contextmanager
def _operation(kds_id: str, operation: str, **counts):
    """Log only operation metadata, never workbook contents or entity names."""
    start = time.monotonic()
    try:
        yield counts
    except Exception as exc:
        logger.warning(
            "AIDP triples %s failed kb=%s counts=%s error=%s elapsed_ms=%.0f",
            operation, kds_id, counts, type(exc).__name__, (time.monotonic() - start) * 1000,
        )
        raise
    logger.info(
        "AIDP triples %s completed kb=%s counts=%s elapsed_ms=%.0f",
        operation, kds_id, counts, (time.monotonic() - start) * 1000,
    )


@aidp_triple_router.post("/triples/query")
async def query_graph_triples(request: Request, kds_id: str, body: GraphTripleQueryRequest):
    await _authorize(request, kds_id, "READ")
    return await run_blocking(
        "aidp-triples-query", graph.query_graph_triples_impl, *_credentials(), kds_id,
        **body.model_dump(), lane="control-io", owner="config",
    )


@aidp_triple_router.post("/triples/export")
async def export_graph_triples(request: Request, kds_id: str, body: GraphExportRequest) -> Response:
    await _authorize(request, kds_id, "READ")
    with _operation(kds_id, f"export-{body.group}-{body.scope}", rows=0) as counts:
        rows = body.items or []
        if body.scope == "all":
            rows = spreadsheet.iter_export_items(*_credentials(), kds_id, body.group)

        def counted_rows():
            for row in rows:
                yield row
                counts["rows"] += 1

        content = await run_blocking(
            "aidp-triples-export", spreadsheet.build_workbook, body.group, body.language, counted_rows(),
            lane="control-io", owner="config",
        )
    return Response(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{body.group}.xlsx"', "Cache-Control": "no-store"},
    )


@aidp_triple_router.post("/triples/preview")
async def preview_graph_triples(request: Request, kds_id: str, group: SheetGroup, file: UploadFile) -> JSONResponse:
    await _authorize(request, kds_id, "EDIT")
    with _operation(kds_id, f"preview-{group}") as counts:
        if not (file.filename or "").lower().endswith(".xlsx"):
            raise AppException(ErrorCode.COMMON_PARAMETER_INVALID, "Expected an .xlsx workbook")
        raw = await file.read(spreadsheet.MAX_FILE_BYTES + 1)
        result = await run_blocking(
            "aidp-triples-preview", spreadsheet.preview_workbook, group, raw, lane="control-io", owner="config",
        )
        counts.update(accepted=len(result["items"]), errors=result["error_count"])
    return JSONResponse(content=result, headers={"Cache-Control": "no-store"})


@aidp_triple_router.post("/triples")
async def add_graph_triples(request: Request, kds_id: str, body: GraphAddTriplesRequest):
    await _authorize(request, kds_id, "EDIT")
    action = "import" if body.is_import else "add"
    with _operation(kds_id, f"{action}-{body.type}", submitted=len(body.items)) as counts:
        result = await run_blocking(
            "aidp-triples-add", graph.add_graph_triples_impl, *_credentials(), kds_id,
            body.type, [item.model_dump(exclude_none=True) for item in body.items], is_import=body.is_import,
            lane="control-io", owner="config",
        )
        counts["added"] = result.get("added_count")
        return result


@aidp_triple_router.post("/triples/delete")
async def delete_graph_triples(request: Request, kds_id: str, body: GraphDeleteTriplesRequest):
    await _authorize(request, kds_id, "EDIT")
    with _operation(kds_id, "delete", submitted=len(body.items)) as counts:
        result = await run_blocking(
            "aidp-triples-delete", graph.delete_graph_triples_impl, *_credentials(), kds_id,
            [item.model_dump() for item in body.items], lane="control-io", owner="config",
        )
        counts["deleted"] = result.get("deleted_count")
        return result


@aidp_triple_router.post("/alias-mappings")
async def update_graph_alias_mapping(request: Request, kds_id: str, body: GraphAliasMappingRequest):
    await _authorize(request, kds_id, "EDIT")
    with _operation(kds_id, f"alias-{body.action}", submitted=len(body.items)):
        return await run_blocking(
            "aidp-alias-update", graph.update_graph_alias_mapping_impl, *_credentials(), kds_id,
            body.action, [item.model_dump(exclude_none=True) for item in body.items],
            lane="control-io", owner="config",
        )


@aidp_triple_router.post("/alias-mappings/query")
async def query_graph_alias_mappings(request: Request, kds_id: str, body: GraphAliasMappingQueryRequest):
    await _authorize(request, kds_id, "READ")
    return await run_blocking(
        "aidp-alias-mappings-query", graph.query_graph_alias_mappings_impl, *_credentials(), kds_id,
        **body.model_dump(), lane="control-io", owner="config",
    )
