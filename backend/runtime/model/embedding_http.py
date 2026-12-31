# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Own HTTP clients for deadline-bound memory embeddings on the Runtime event loop."""

import asyncio
from collections import Counter, OrderedDict
from contextlib import asynccontextmanager
from http.cookiejar import CookieJar, DefaultCookiePolicy

import httpx

_MAX_IDLE_CLIENTS = 20
_LIMITS = httpx.Limits(max_connections=50, max_keepalive_connections=20, keepalive_expiry=60)
_POOLS = {}


class EmbeddingHttpPool:
    """Keep busy clients leased and bound the number of idle tenant origins."""

    def __init__(self):
        self._clients = {}
        self._users = Counter()
        self._idle = OrderedDict()

    @asynccontextmanager
    async def acquire(self, tenant_id: str, endpoint: str, verify: bool):
        url = httpx.URL(endpoint)
        key = (tenant_id, url.scheme, url.host, url.port, verify)
        client = self._clients.get(key)
        if client is None:
            # Never retain upstream cookies between calls, even after credential rotation.
            client = httpx.AsyncClient(
                verify=verify, trust_env=False, limits=_LIMITS,
                timeout=httpx.Timeout(5, pool=1),
                cookies=CookieJar(policy=DefaultCookiePolicy(allowed_domains=())),
            )
            self._clients[key] = client
        self._idle.pop(key, None)
        self._users[key] += 1
        try:
            yield client
        finally:
            self._users[key] -= 1
            if not self._users[key]:
                del self._users[key]
                self._idle[key] = None
                if len(self._idle) > _MAX_IDLE_CLIENTS:
                    oldest, _ = self._idle.popitem(last=False)
                    await self._clients.pop(oldest).aclose()

    async def aclose(self):
        clients = list(self._clients.values())
        self._clients.clear()
        self._idle.clear()
        await asyncio.gather(*(client.aclose() for client in clients))


def current_embedding_pool() -> EmbeddingHttpPool | None:
    return _POOLS.get(asyncio.get_running_loop())


@asynccontextmanager
async def embedding_http_lifespan():
    """Never share async connections with a different event loop or lifespan."""
    loop = asyncio.get_running_loop()
    if loop in _POOLS:
        raise RuntimeError("Embedding HTTP pool already started on this loop")
    pool = _POOLS[loop] = EmbeddingHttpPool()
    try:
        yield pool
    finally:
        del _POOLS[loop]
        await pool.aclose()
