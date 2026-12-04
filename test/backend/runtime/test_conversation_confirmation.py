# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

from unittest.mock import call

import pytest
from fastapi import HTTPException
from sqlalchemy.exc import SQLAlchemyError

from contracts.agentos import AgentRunReference, AgentStop
from infrastructure.agentos_identity import ServicePrincipal
from infrastructure.rdb.agent_admission import AdmissionScopeError
from runtime.agentos import conversation_confirmation as confirmation

_REFERENCE = AgentRunReference(conversation_id=42, run_id="a" * 32)
_ACTOR = ServicePrincipal("owner", "tenant")


@pytest.mark.parametrize("error,status", [(None, 404), (AdmissionScopeError, 404), (SQLAlchemyError, 503)])
async def test_missing_or_unavailable_confirmation_leaves_runs_untouched(mocker, error, status):
    mocker.patch.object(confirmation, "run_blocking", return_value=None, side_effect=error)
    stop = mocker.patch.object(confirmation, "stop_run")

    with pytest.raises(HTTPException) as failure:
        await confirmation.confirm_conversation(_REFERENCE, _ACTOR)

    assert failure.value.status_code == status
    stop.assert_not_awaited()


async def test_changed_turn_stops_the_unbound_run_and_releases_its_claim(mocker):
    execute = mocker.patch.object(confirmation, "run_blocking", side_effect=[confirmation.PreparedTurnConflict, None])
    stop = mocker.patch.object(confirmation, "stop_run")
    stop.side_effect = HTTPException(404)

    with pytest.raises(HTTPException) as failure:
        await confirmation.confirm_conversation(_REFERENCE, _ACTOR)

    assert failure.value.status_code == 409
    stop.assert_awaited_once_with(AgentStop(**_REFERENCE.model_dump(), prevent_start=True), _ACTOR)
    assert execute.await_args_list == [
        call("agentos-confirm-prepared-turn", confirmation.confirm_admitted_turn, _REFERENCE, "owner", "tenant",
             lane="control-io", owner="runtime"),
        call("agentos-reject-unbound-turn", confirmation.reject_unconfirmed_turn, _REFERENCE, "owner", "tenant",
             lane="control-io", owner="runtime"),
    ]
