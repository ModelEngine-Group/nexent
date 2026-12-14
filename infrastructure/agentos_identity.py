# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Bind AgentOS signing to the platform configuration."""

from contracts.constants import environment
from nexent_agentos import identity
from nexent_agentos.identity import (
    AgentOSIdentityError as AgentOSIdentityError,
    ServicePrincipal as ServicePrincipal,
    read_bearer_token as read_bearer_token,
)


def sign_call(operation, body, principal):
    return identity.sign_call(operation, body, principal, secret=environment.JWT_SECRET)


def verify_call(token, operation, body):
    return identity.verify_call(token, operation, body, secret=environment.JWT_SECRET)
