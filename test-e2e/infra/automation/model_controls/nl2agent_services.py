# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Explicit network prerequisites for the isolated NL2Agent runtime cases."""

import os
from contextlib import contextmanager

from redis import Redis
from redis.exceptions import RedisError

from shared.asset_registry import AssetDependencyError


def require_nl2agent_service(name: str) -> str:
    variable = f"NEXENT_TEST_NL2AGENT_{name}_URL"
    url = os.environ.get(variable, "").strip()
    if not url:
        raise AssetDependencyError(
            "services", f"nl2agent-{name.lower()}",
            detail=f"Set {variable} in the machine-local test environment to a disposable test service.",
        )
    return url


@contextmanager
def nl2agent_test_redis():
    with Redis.from_url(require_nl2agent_service("REDIS"), decode_responses=True,
                        socket_connect_timeout=5, socket_timeout=5) as redis:
        try:
            redis.ping()
        except RedisError as exc:
            raise AssetDependencyError(
                "services", "nl2agent-redis",
                detail="The Redis service configured by NEXENT_TEST_NL2AGENT_REDIS_URL did not answer PING.",
            ) from exc
        yield redis
