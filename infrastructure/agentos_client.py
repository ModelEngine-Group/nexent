# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Supply platform settings and telemetry to the standalone AgentOS client."""

from contracts.constants import environment
from nexent.monitor import get_monitoring_manager
from nexent_agentos.client import AgentOSClient as ProtocolClient, log_agentos_response as log_agentos_response


class AgentOSClient(ProtocolClient):
    def __init__(self, runtime_url, create_client):
        super().__init__(
            runtime_url, create_client, secret=environment.JWT_SECRET,
            trace_headers=lambda: get_monitoring_manager().get_trace_headers(),
            stream_open_timeout=environment.AGENTOS_STREAM_OPEN_TIMEOUT_SECONDS,
        )


def management_client():
    """Use the internal service address for signed callbacks without inheriting proxy settings."""
    import httpx

    return AgentOSClient(environment.MANAGEMENT_AGENTOS_URL, lambda **kw: httpx.AsyncClient(trust_env=False, **kw))
