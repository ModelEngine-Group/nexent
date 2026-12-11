# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""The Agent grant at the Runtime entry points that compile a persisted Agent.

The resource catalogs behind compilation are replaced; the grant decision and
its lookups stay real.
"""

import pytest

from contracts.agentos import RunInput
from contracts.errors.exceptions import WorkbenchError
from infrastructure.agentos_identity import ServicePrincipal
from permissions.grants import GrantAction
from runtime.agentos import persisted_agent_preparation as persisted
from test.common.agent_grants import AgentGrants

ACTOR = ServicePrincipal("actor", "a")
AGENT = {"agent_id": 7, "tenant_id": "a", "created_by": "author"}


@pytest.fixture
def grants(mocker):
    table = AgentGrants(mocker)
    # The Runtime actor is a member of the group that receives the grants.
    table.join("actor", 7)
    return table


@pytest.fixture
def preparation(mocker):
    """Serve the Agent row in place of the catalogs and stop before snapshot compilation."""
    mocker.patch.object(persisted, "get_user_role_by_tenant", return_value="USER")
    mocker.patch.object(persisted, "build_evaluation_input")
    mocker.patch.object(persisted, "compile_snapshot")
    build = mocker.patch.object(persisted, "_PersistedAgentPreparation")
    build.return_value.read_agent.return_value = dict(AGENT)
    build.return_value.compile_tree.return_value = (object(), [], {}, {})
    return build.return_value


def compile_persisted(**options):
    return persisted.compile_persisted_snapshot(7, 3, "hello", ACTOR, **options)


def compile_conversation(**options):
    return persisted.compile_native_conversation_snapshot(7, 3, None, RunInput(query="hello"), ACTOR, **options)


def assert_not_runnable(error):
    assert error.value.code == "AGENT_NOT_RUNNABLE"
    assert error.value.status_code == 403


class TestPersistedSnapshot:
    def test_a_run_on_the_callers_behalf_without_a_grant_is_denied(self, grants, preparation):
        with pytest.raises(WorkbenchError) as error:
            compile_persisted(require_grant=True)

        assert_not_runnable(error)
        preparation.read_agent.assert_called_once_with(7, 3)
        preparation.compile_tree.assert_not_called()
        persisted.compile_snapshot.assert_not_called()

    @pytest.mark.parametrize("grant", [GrantAction.VIEW, GrantAction.EDIT])
    def test_a_run_on_the_callers_behalf_with_a_grant_is_compiled(self, grants, preparation, grant):
        grants.grant(7, grant)

        assert compile_persisted(require_grant=True) is persisted.compile_snapshot.return_value
        preparation.compile_tree.assert_called_once()

    def test_a_published_endpoint_run_is_not_subject_to_the_grant(self, grants, preparation):
        """A2A leaves the grant out: an enabled endpoint with a published version is a publication."""

        assert compile_persisted() is persisted.compile_snapshot.return_value
        preparation.compile_tree.assert_called_once()

    def test_the_grant_is_checked_only_for_callers_that_run_on_their_own_behalf(self, mocker, preparation):
        check = mocker.patch.object(persisted, "require_agent_runnable")
        role = mocker.patch.object(persisted, "get_user_role_by_tenant", return_value="USER")

        compile_persisted()
        check.assert_not_called()
        role.assert_not_called()

        compile_persisted(require_grant=True)
        check.assert_called_once_with(AGENT, user_id="actor", user_role="USER")
        role.assert_called_once_with(user_id="actor", tenant_id="a")


class TestNativeConversationSnapshot:
    def test_a_conversation_run_without_a_grant_is_denied(self, grants, preparation):
        with pytest.raises(WorkbenchError) as error:
            compile_conversation()

        assert_not_runnable(error)
        preparation.read_agent.assert_called_once_with(7, 3)
        preparation.compile_tree.assert_not_called()

    @pytest.mark.parametrize("grant", [GrantAction.VIEW, GrantAction.EDIT])
    def test_a_conversation_run_with_a_grant_is_compiled(self, grants, preparation, grant):
        grants.grant(7, grant)

        assert compile_conversation() is persisted.compile_snapshot.return_value
        preparation.compile_tree.assert_called_once()

    def test_an_authorized_agent_skips_the_grant_check(self, grants, preparation):
        """Debug passes an Agent that ``authorize_debug_version`` has already checked."""
        authorized = {**AGENT, "created_by": "someone-else"}

        assert compile_conversation(debug=True, authorized_agent=authorized) is persisted.compile_snapshot.return_value

        preparation.read_agent.assert_not_called()
        grants.open_session.assert_not_called()
        assert preparation.compile_tree.call_args.kwargs["root_info"] == authorized

    def test_a_debug_run_without_an_authorized_agent_is_still_checked(self, grants, preparation):
        with pytest.raises(WorkbenchError):
            compile_conversation(debug=True)

        preparation.compile_tree.assert_not_called()

    def test_a_grant_on_another_agent_does_not_allow_the_run(self, grants, preparation):
        grants.grant(8, GrantAction.EDIT)

        with pytest.raises(WorkbenchError):
            compile_conversation()
