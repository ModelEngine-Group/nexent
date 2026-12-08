# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Share revocable Creator tool grants between old and new Runtime workers."""

import json
from dataclasses import asdict, dataclass

from contracts.agentos import NL2AgentToolCall

from infrastructure.agentos_identity import ServicePrincipal
from infrastructure.rdb.client import get_db_session
from infrastructure.rdb.conversation_state import tenant_membership_matches
from infrastructure.redis.client import get_redis_client


@dataclass(frozen=True)
class NL2AgentToolScope:
    agent_id: int
    user_id: str
    tenant_id: str
    policy_clarification: bool
    run_id: str = ""
    conversation_id: str = ""
    resource_pending: bool = False


class NL2AgentToolScopeUnavailable(RuntimeError):
    """The run scope store cannot be used."""


def grant_key(run_id: str) -> str:
    return f"agentos:nl2agent:grant:{run_id}"


def grant_redis():
    client = get_redis_client()
    if client is None:
        raise NL2AgentToolScopeUnavailable("NL2Agent run scope storage is unavailable")
    return client


def open_nl2agent_tool_grant(
    scope: NL2AgentToolScope, *, redis_client=grant_redis,
) -> None:
    if not redis_client().set(grant_key(scope.run_id), json.dumps(asdict(scope)), ex=3600, nx=True):
        raise NL2AgentToolScopeUnavailable("NL2Agent run scope already exists")


def close_nl2agent_tool_grant(run_id: str, *, redis_client=grant_redis) -> None:
    redis_client().delete(grant_key(run_id))


def load_nl2agent_tool_grant(
    call: NL2AgentToolCall, actor: ServicePrincipal, *,
    redis_client=grant_redis, sessions=get_db_session, membership_matches=tenant_membership_matches,
) -> NL2AgentToolScope | None:
    raw = redis_client().get(grant_key(call.run_id))
    if raw is None:
        return None
    scope = NL2AgentToolScope(**json.loads(raw))
    if (scope.run_id, scope.user_id, scope.tenant_id, scope.agent_id) != (
        call.run_id, actor.user_id, actor.tenant_id, call.agent_id,
    ):
        return None
    with sessions() as session:
        if not membership_matches(session, actor.user_id, actor.tenant_id):
            return None
    return scope
