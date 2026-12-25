# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Select one trusted, installed provider for Ops. PostgreSQL remains authoritative."""

from importlib.metadata import entry_points

from infrastructure.trajectory_index import IndexSettings, StepIndex


def create_step_index(config) -> StepIndex | None:
    """Only explicitly configured external providers receive projection data."""
    backend = config.TRAJECTORY_STEP_INDEX_BACKEND
    if not config.TRAJECTORY_STEP_SEARCH_ENABLED or backend == "postgresql":
        return None
    url = config.TRAJECTORY_STEP_INDEX_URL
    key = config.TRAJECTORY_STEP_INDEX_API_KEY
    name = config.TRAJECTORY_STEP_INDEX_NAME
    if backend == "elasticsearch":
        from elasticsearch import Elasticsearch

        from infrastructure.trajectory_index.elasticsearch import ElasticsearchStepIndex

        if not url:
            url = config.ES_HOST
            key = key or config.ES_API_KEY
        if not url:
            raise ValueError("Elasticsearch step indexing requires an endpoint")
        client = Elasticsearch(url, api_key=key or None, request_timeout=5, max_retries=0, retry_on_timeout=False)
        try:
            return ElasticsearchStepIndex(client, name)
        except Exception:
            client.close()
            raise
    # A provider must be installed by the operator. Never interpret request data or an import path as code.
    providers = entry_points(group="nexent.trajectory_step_indexes", name=backend)
    if not backend or len(providers) != 1:
        raise ValueError("Configure exactly one installed trajectory step index provider")
    factory = next(iter(providers)).load()
    index = factory(IndexSettings(url=url, api_key=key, index_name=name))
    if not isinstance(index, StepIndex):
        close = getattr(index, "close", None)
        if callable(close):
            close()
        raise TypeError("Invalid trajectory step index provider")
    return index
