# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Connect the AgentOS server to the Runtime identity context."""

from contracts.constants import environment
from gateway.identity.context import identity_context
from nexent_agentos.server import AgentOSMiddleware as ProtocolMiddleware


class AgentOSMiddleware(ProtocolMiddleware):
    def __init__(self, app):
        super().__init__(app, secret=environment.JWT_SECRET, identity_context=identity_context)
