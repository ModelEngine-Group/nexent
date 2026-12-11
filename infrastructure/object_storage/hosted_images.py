# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Private, platform-owned storage for uploaded hosted Agent archives."""

from functools import lru_cache

from contracts.constants import environment
from nexent.storage.storage_client_factory import (
    MinIOStorageConfig,
    create_storage_client_from_config,
)


@lru_cache(maxsize=1)
def hosted_image_store():
    """Keep hosted archives outside the user-facing file bucket."""
    if not environment.HOSTED_AGENT_STORAGE_BUCKET or environment.HOSTED_AGENT_STORAGE_BUCKET == environment.MINIO_DEFAULT_BUCKET:
        raise ValueError("Hosted images require a dedicated private bucket")
    return create_storage_client_from_config(MinIOStorageConfig(
        endpoint=environment.MINIO_ENDPOINT, access_key=environment.MINIO_ACCESS_KEY,
        secret_key=environment.MINIO_SECRET_KEY, region=environment.MINIO_REGION,
        default_bucket=environment.HOSTED_AGENT_STORAGE_BUCKET, secure=environment.MINIO_SECURE,
    ))
