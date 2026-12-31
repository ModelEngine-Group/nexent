# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Verify a persisted Workbench mount through real admission and HTTP paths."""

import asyncio
import json

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import inspect

from contracts.agent.requests import AgentRequest, WorkbenchSessionConfig
from agentos.protocol import AgentRunReference, CompatibilityConversationRun, ManagementOperation, WorkbenchSkillLookup
from agentos.identity import ServicePrincipal
from permission.identity.agentos import sign_call
from infrastructure.rdb import (
    agent_admission, conversation_admission_state, conversation_staging, first_conversation_submission,
)
from infrastructure.rdb.conversation_record import ConversationRecord
from infrastructure.workbench_credentials import conversation_mount_scope, open_workbench_config
from management.api.agent import workbench_callback
from management.api.conversation import management as conversation_management
from model_controls.runtime import runtime_fixture
from runtime.agentos.conversation import first_turn as first_conversation

SECRET = "synthetic-workbench-tavily-key"
pytestmark = [pytest.mark.case_id("WB-SKILL-CREDENTIALS-D3-001"), pytest.mark.stage("D3")]


@pytest.mark.parametrize("queued", [False, True], ids=["direct", "first-turn-queue"])
def test_sealed_mount_credentials(monkeypatch, queued):
    with runtime_fixture(monkeypatch) as runtime:
        storage = runtime.storage
        actor = ServicePrincipal(storage["owner"], storage["tenant"])
        monkeypatch.setattr(conversation_management, "ENABLE_AGENT_WORKBENCH", True)
        key = "first-" + "4" * 32 if queued else "owned-fixture"
        marker = agent_admission.conversation_claim_scope(actor.user_id, actor.tenant_id, key)
        config = WorkbenchSessionConfig.model_validate({
            "mode": "generic_chat", "skill_mounts": [
                {"skill_id": 7, "config_values": {"tavily_api_key": SECRET, "max_results": 0}},
            ],
        })
        raw = config.model_dump(mode="json")
        staged_turn = {
            "query": "Fixture", "minio_files": [], "agent_id": runtime.agent_id, "chat_mode": "execution",
            "workbench_update": {"config": raw, "version": 1, "expected_version": 0},
            "workbench_skill_root": {"agent_id": runtime.agent_id, "version_no": 1},
        }
        title = "Workbench credential fixture"
        if queued:
            request = AgentRequest(query="Fixture", entrypoint="workbench", workbench=config)
            payload = CompatibilityConversationRun(request=request.model_dump(mode="json"), idempotency_key=key)
            first_receipt, _ = first_conversation_submission.enqueue_first_turn(
                payload, request, actor, runtime.agent_id, title,
            )
            conversation_id = first_receipt["conversation_id"]
            with storage["sessions"]() as db:
                queued_turn = db.get(agent_admission.ConversationRunAdmission, marker).prepared_user_turn
                initial = db.get(ConversationRecord, conversation_id).workbench_config
                assert SECRET not in json.dumps([queued_turn, initial])
                assert open_workbench_config(initial, conversation_mount_scope(actor.user_id, conversation_id)) == raw
            job, = first_conversation_submission.take_queued_turns(1)
            ref = job.reference

            async def stage_claimed(_payload, restored, principal, *, first_job):
                assert principal == actor and first_job == job
                assert restored.workbench.model_dump(mode="json") == raw
                return conversation_staging.stage_turn(
                    marker, ref, actor.user_id, actor.tenant_id, 0, staged_turn, initial_title=title,
                    saved_user=job.source, first_lease=job.lease,
                )

            async def observe_staged(turn, principal):
                assert principal == actor
                assert turn.reference == ref

            monkeypatch.setattr(first_conversation, "_stage_claimed", stage_claimed)
            monkeypatch.setattr(first_conversation, "admit_staged_conversation", observe_staged)
            asyncio.run(first_conversation._prepare_job(job))
        else:
            conversation_id = conversation_staging.allocate_conversation_id()
            claim = agent_admission.claim_conversation_run(marker, "d" * 64, actor.user_id, actor.tenant_id)
            ref = AgentRunReference(conversation_id=conversation_id, run_id=claim.run_id)
            conversation_staging.stage_turn(
                marker, ref, actor.user_id, actor.tenant_id, 0, staged_turn, initial_title=title,
            )
        operation = ManagementOperation.WORKBENCH_SKILL_MOUNTS
        lookup = WorkbenchSkillLookup(**ref.model_dump(), agent_id=runtime.agent_id, agent_version=1, workbench_version=1)
        body = lookup.model_dump_json().encode()
        app = FastAPI()
        app.include_router(workbench_callback.router)
        app.include_router(conversation_management.router)

        def callback(client, principal):
            token = sign_call(operation, body, principal)
            return client.post(operation.value, content=body, headers={"Authorization": f"Bearer {token}"})

        with storage["sessions"]() as db:
            pending = db.get(agent_admission.ConversationRunAdmission, marker).prepared_user_turn
            saved = db.get(ConversationRecord, conversation_id).workbench_config
            assert SECRET not in json.dumps([pending, saved])
            assert open_workbench_config(saved, conversation_mount_scope(actor.user_id, conversation_id)) == raw
        with TestClient(app) as client:
            staged = callback(client, actor)
            assert staged.status_code == 200 and staged.json()["mounts"] == raw["skill_mounts"]
            assert callback(client, ServicePrincipal("another-fixture-user", actor.tenant_id)).status_code == 404
            accepted = conversation_admission_state.confirm_admitted_turn(ref, actor.user_id, actor.tenant_id)
            assert accepted is not None
            admitted = callback(client, actor)
            assert admitted.status_code == 200 and admitted.headers["Cache-Control"] == "no-store"
            assert admitted.json()["mounts"] == raw["skill_mounts"]

            headers = {"Authorization": "Bearer fixture-owner"}
            history = client.get(f"/conversation/{conversation_id}", headers=headers)
            assert history.status_code == 200, history.text
            row, = history.json()["data"]
            public = row["workbench_config"]
            projected = public["skill_mounts"][0]["config_values"]
            assert projected == {"tavily_api_key": "********", "max_results": 0}
            projected["max_results"] = 9
            updated = client.patch(f"/conversation/{conversation_id}/workbench-config", headers=headers,
                                   json={"config": public, "expected_version": 1})
            assert updated.status_code == 200, updated.text
            assert updated.json()["data"]["workbench_config_version"] == 2
            for response in (history, updated):
                assert SECRET not in response.text and "_workbench_mount_credentials" not in response.text
            assert callback(client, actor).status_code == 404
        with storage["sessions"]() as db:
            saved = db.get(ConversationRecord, conversation_id).workbench_config
            assert SECRET not in json.dumps(saved)
            restored = open_workbench_config(saved, conversation_mount_scope(actor.user_id, conversation_id))
            assert restored["skill_mounts"][0]["config_values"] == {"tavily_api_key": SECRET, "max_results": 9}
    assert not inspect(storage["engine"]).has_schema(storage["schema"])
