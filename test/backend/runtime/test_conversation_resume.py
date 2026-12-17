
# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

from datetime import datetime, timezone

import pytest
from fastapi import HTTPException
from sqlalchemy.exc import SQLAlchemyError

from agentos.protocol import AgentActiveRun, AgentRunReference, AgentRunState
from agentos.errors import RuntimeServiceUnavailableError
from infrastructure.agentos_identity import ServicePrincipal
from infrastructure.rdb.agent_admission import AdmissionScopeError
from runtime.agentos.conversation import resume as conversation_resume

_ACTOR = ServicePrincipal("actor", "tenant")
_REF = AgentRunReference(conversation_id=42, run_id="a" * 32)


@pytest.fixture
def state_read(mocker):
    return mocker.patch.object(conversation_resume, "run_blocking")


@pytest.mark.parametrize("assistant_id,kind", [(None, "pending"), (17, "prepared")])
async def test_local_resume_resolves_existing_staging(state_read, mocker, assistant_id, kind):
    state_read.return_value = conversation_resume.store.PreparedTurn(
        _REF, _ACTOR.user_id, _ACTOR.tenant_id, 1, assistant_id, datetime.now(timezone.utc),
    )
    active = mocker.patch.object(conversation_resume, "find_active")

    plan = await conversation_resume.resolve_cursorless_plan(_REF.conversation_id, _ACTOR)

    assert plan.kind == kind
    assert (plan.cursor.run_id if plan.cursor else None) == (_REF.run_id if assistant_id else None)
    assert state_read.await_args.args[1:] == (
        conversation_resume.store.read_cursorless_resume, _REF.conversation_id, _ACTOR.user_id, _ACTOR.tenant_id,
    )
    active.assert_not_awaited()


@pytest.mark.parametrize("matched", [True, False])
async def test_local_resume_checks_legacy_receipt_against_journal(state_read, mocker, matched):
    state_read.return_value = conversation_resume.store.LegacyResumeReceipt(_REF.run_id, 17, "stopped")
    inspect = mocker.patch.object(conversation_resume, "inspect_run", return_value=AgentRunState(
        **_REF.model_dump(), assistant_message_id=17 if matched else 18, status="stopped",
        cancellation_requested=True, latest_event_id=None,
    ))
    active = mocker.patch.object(conversation_resume, "find_active", return_value=AgentActiveRun(run_id=None))

    plan = await conversation_resume.resolve_cursorless_plan(_REF.conversation_id, _ACTOR)

    assert plan.kind == ("settled" if matched else "fallback")
    assert plan.status == ("stopped" if matched else None)
    assert inspect.await_args.args[0].run_id == _REF.run_id
    assert inspect.await_args.args[1] == _ACTOR
    assert active.await_count == int(not matched)


async def test_local_resume_uses_exact_active_run_and_unit(state_read, mocker):
    state_read.side_effect = [None, 3]
    mocker.patch.object(conversation_resume, "find_active", return_value=AgentActiveRun(run_id=_REF.run_id))
    mocker.patch.object(conversation_resume, "inspect_run", return_value=AgentRunState(
        **_REF.model_dump(), assistant_message_id=17, status="running",
        cancellation_requested=False, latest_event_id=None,
    ))

    plan = await conversation_resume.resolve_cursorless_plan(_REF.conversation_id, _ACTOR)

    assert plan.kind == "legacy"
    assert plan.cursor.run_id == _REF.run_id
    assert plan.last_unit == 3
    assert state_read.await_args.args[1:] == (
        conversation_resume.store.read_legacy_resume_index, _REF.conversation_id, 17, _ACTOR.user_id, _ACTOR.tenant_id,
    )


async def test_local_resume_rejects_wrong_scope_without_reading_runtime_state(state_read, mocker):
    state_read.side_effect = AdmissionScopeError
    active = mocker.patch.object(conversation_resume, "find_active")

    with pytest.raises(HTTPException) as error:
        await conversation_resume.resolve_cursorless_plan(_REF.conversation_id, _ACTOR)

    assert error.value.status_code == 403
    active.assert_not_awaited()


async def test_local_resume_preserves_unavailable_contract(state_read):
    state_read.side_effect = SQLAlchemyError

    with pytest.raises(RuntimeServiceUnavailableError, match="resume state is unavailable"):
        await conversation_resume.resolve_cursorless_plan(_REF.conversation_id, _ACTOR)
