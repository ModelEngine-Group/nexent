# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Bind record and step reads to one verified Ops caller without caching their grants."""

from functools import partial

from contracts.system.trajectory_queries import (
    FacetPage,
    RecordsPage,
    RecordsQuery,
    TrajectoryQueries,
)

from . import collection, step_search
from .access import Actor


def queries_for(service, actor: Actor) -> TrajectoryQueries:
    def records(request: RecordsQuery) -> RecordsPage | FacetPage:
        if request.facet:
            return collection.facets(
                service,
                actor,
                request.filters,
                request.facet,
                search=request.search,
                cursor=request.cursor,
                limit=request.limit,
            )
        return collection.records(
            service,
            actor,
            request.filters,
            view=request.view,
            page=request.page,
            page_size=request.page_size,
            sort_by=request.sort_by,
            sort_order=request.sort_order,
        )

    return TrajectoryQueries(records=records, steps=partial(step_search.search_steps, service, actor))
