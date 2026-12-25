# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Use the deployed query endpoints through a caller-owned, authenticated HTTP client."""

from typing import TypeVar

import httpx
from pydantic import TypeAdapter

# isort: split
from contracts.system.trajectory_queries import (
    DiagnosisHistoryQuery,
    DiagnosisPage,
    FacetPage,
    RecordsPage,
    RecordsQuery,
    StepPage,
    StepSearchQuery,
    TrajectoryQueries,
    TrajectoryRequest,
)

_RECORDS = TypeAdapter(RecordsPage)
_FACETS = TypeAdapter(FacetPage)
_STEPS = TypeAdapter(StepPage)
_DIAGNOSES = TypeAdapter(DiagnosisPage)
_Page = TypeVar("_Page")


def _payload(request: TrajectoryRequest) -> dict:
    return request.model_dump(mode="json", exclude_none=True, exclude_defaults=True)


def _read(response: httpx.Response, schema: TypeAdapter[_Page], *, ops: bool) -> _Page:
    response.raise_for_status()
    try:
        page = response.json()
        if ops:
            if not isinstance(page, dict) or type(page.get("code")) is not int or page["code"] != 0:
                raise ValueError
            page = page.get("data")
        # Check the required pagination contract, preserving additional fields from newer servers.
        schema.validate_python(page, strict=True)
        return page
    except ValueError:
        raise ValueError("Invalid trajectory query response") from None


def gateway_queries(client: httpx.Client) -> TrajectoryQueries:
    """Bind all three reads to the supplied Gateway origin and session. The caller closes the client."""

    def records(request: RecordsQuery) -> RecordsPage | FacetPage:
        response = client.get("/api/trajectory/records", params=_payload(request), follow_redirects=False)
        if request.facet:
            return _read(response, _FACETS, ops=True)
        return _read(response, _RECORDS, ops=True)

    def steps(request: StepSearchQuery) -> StepPage:
        response = client.post("/api/trajectory/steps/search", json=_payload(request), follow_redirects=False)
        return _read(response, _STEPS, ops=True)

    def diagnoses(request: DiagnosisHistoryQuery) -> DiagnosisPage:
        response = client.get("/api/attribution/history", params=_payload(request), follow_redirects=False)
        return _read(response, _DIAGNOSES, ops=False)

    return TrajectoryQueries(records=records, steps=steps, diagnoses=diagnoses)
