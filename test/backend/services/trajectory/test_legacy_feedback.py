# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Historical links require unique, verified receipts and must survive safe retries."""

import json
from contextlib import nullcontext
from unittest.mock import Mock
from uuid import uuid4

import pytest
from ops.services.trajectory.legacy_feedback import (
    RunEvidence,
    backfill_identity,
    unique_receipts,
)
from ops.services.trajectory.projection import Projector

from infrastructure.trace.trajectory_store import CaptureIdentity


def run(**extra):
    return {
        "trajectory_id": str(uuid4()), "turn_no": 25, "source_message_id": "73",
        "publication_no": 1, "capture_state": "ready", **extra,
    }


def test_legacy_feedback_is_bound_by_source_not_turn_number():
    item = run()
    assert unique_receipts([item]) == [
        {"tid": item["trajectory_id"], "turn_no": 25, "question_id": 73}
    ]


@pytest.mark.parametrize("extra", [
    {"source_message_id": None}, {"source_message_id": ["73"]}, {"source_message_id": "073"},
    {"source_message_id": "2147483648"}, {"capture_state": "expired"}, {"capture_state": "corrupt"},
    {"cleanup_reason": "manual"}, {"publication_no": None}, {"turn_no": 0},
])
def test_invalid_or_unavailable_receipts_are_skipped(extra):
    assert not unique_receipts([run(**extra)])


def test_retries_are_ambiguous_even_after_an_attempt_expires():
    assert not unique_receipts([run(), run(turn_no=28, capture_state="expired")])


def test_preview_is_read_only_and_apply_rechecks_the_locked_manifest():
    store, repo, directory = Mock(), Mock(), Mock()
    store._session.return_value = nullcontext(directory)
    identity = CaptureIdentity("t", "u", "19", "3")
    item = run()
    directory.read_json.return_value = {"runs": [item]}
    repo.link_legacy_replies.return_value = 1
    assert backfill_identity(store, repo, identity, apply=False) == 1
    store._session.assert_called_with(identity, read_only=True)
    repo.link_legacy_replies.assert_called_once_with(identity, unique_receipts([item]), apply=False)
    directory.read_json.return_value = {"runs": [item, run(turn_no=26)]}
    assert backfill_identity(store, repo, identity, apply=True) == 0
    store._session.assert_called_with(identity, read_only=False)
    repo.link_legacy_replies.assert_called_once()


def test_summary_worker_retries_linking_after_failure_without_rewriting_metrics():
    store, repo, directory = Mock(), Mock(), Mock()
    identity = CaptureIdentity("t", "u", "19", "3")
    item = run()
    store.manifest.return_value = directory.read_json.return_value = {"runs": [item], "revision": 5}
    store._session.return_value = nullcontext(directory)
    projector = Projector(store, repo)
    projector._versions.put((item["trajectory_id"], None, "ready", 1, "available"), True, 512)
    repo.link_legacy_replies.side_effect = [RuntimeError("busy"), 1]
    with pytest.raises(RuntimeError, match="busy"):
        projector.sync(identity)
    projector.sync(identity)
    projector.sync(identity)
    assert repo.link_legacy_replies.call_count == 2
    repo.sync.assert_not_called()


def test_command_previews_only_the_requested_scope_and_skips_revoked_archives(mocker):
    from ops.scripts import backfill_trajectory_reply_links as command

    store, repo = Mock(), Mock()
    store.identities.return_value = ["visible", "revoked"]
    run_one = mocker.patch.object(command, "backfill_identity", side_effect=[2, PermissionError()])
    assert command.backfill(store, repo, tenant="t", conversation="19") == {
        "apply": False, "conversations": 1, "links": 2, "unavailable": 1,
    }
    store.identities.assert_called_once_with(tenant_ids={"t"}, conversation_ids={"19"})
    run_one.assert_any_call(store, repo, "visible", apply=False)


def root_request(identity, item, **changes):
    values = {
        "tenant.id": identity.tenant_id, "nexent.owner_user_id": identity.owner_user_id,
        "conversation.id": identity.conversation_id, "nexent.trajectory_id": item["trajectory_id"],
        "nexent.turn_id": item["turn_id"], "openinference.span.kind": "AGENT", "nexent.trajectory.root": True,
        "nexent.agent_run_id": "a" * 32,
        "metadata": json.dumps({"tenant_id": identity.tenant_id, "conversation_id": int(identity.conversation_id),
                                "agentos_run_id": "a" * 32, "is_debug": False}),
        **changes,
    }
    attrs = [{"key": k, "value": {"boolValue" if isinstance(v, bool) else "stringValue": v}}
             for k, v in values.items()]
    return {"resourceSpans": [{"scopeSpans": [{"spans": [{"attributes": attrs}]}]}]}


@pytest.mark.parametrize("changes", [
    {"tenant.id": "other"}, {"nexent.owner_user_id": "other"}, {"conversation.id": "20"},
    {"nexent.turn_id": "other"}, {"nexent.trajectory_id": "other"}, {"nexent.agent_run_id": "b" * 32},
    {"metadata": "{"}, {"metadata": "[]"}, {"nexent.trajectory.root": False}, {"openinference.span.kind": "TOOL"},
])
def test_untrusted_root_never_supplies_a_receipt(changes):
    identity = CaptureIdentity("t", "u", "19", "3")
    item = run(source_message_id=None, turn_id=str(uuid4()))
    evidence = RunEvidence(identity, item)
    list(evidence.observe([root_request(identity, item, **changes)]))
    assert evidence.run_id is None


def test_exact_run_receipt_rejects_duplicate_roots_and_rechecked_manifest_changes():
    identity = CaptureIdentity("t", "u", "19", "3")
    item = run(source_message_id=None, turn_id=str(uuid4()), confirmed_sha256="verified")
    request = root_request(identity, item)
    evidence = RunEvidence(identity, item)
    assert list(evidence.observe([request])) == [request]
    assert evidence.run_id == "a" * 32
    verified = {item["trajectory_id"]: ("verified", evidence.run_id)}
    assert unique_receipts([item], verified) == [
        {"tid": item["trajectory_id"], "turn_no": 25, "run_id": "a" * 32},
    ]
    assert not unique_receipts([{**item, "confirmed_sha256": "changed"}], verified)
    assert not unique_receipts([{**item, "capture_state": "expired"}], verified)
    assert not unique_receipts([{**item, "source_message_id": "invalid"}], verified)
    list(evidence.observe([request]))
    assert evidence.run_id is None
