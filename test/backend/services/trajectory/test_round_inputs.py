# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Execution inputs are bound to the authorized archive, never to a row position."""

from contextlib import nullcontext
from copy import deepcopy
from unittest.mock import Mock
from uuid import uuid4

import pytest
import test_collection as fixtures
from ops.services.trajectory.access import Actor
from ops.services.trajectory.archive import Archive
from ops.services.trajectory.primitives import QueryError

service = fixtures.service
ACTOR = Actor("admin", "t", "OPS")


def setup_archive(service):
    archive = service.archive
    archive.run = lambda *args: Archive.run(archive, *args)
    meta = archive.manifest.return_value
    for n, run in enumerate(meta["runs"]):
        run["source_message_id"] = str(23 - n)
    return meta, [run["trajectory_id"] for run in meta["runs"]]


def test_round_inputs_join_on_source_ids_and_omit_unavailable_or_foreign_runs(service):
    meta, ids = setup_archive(service)
    meta["runs"][2]["cleanup_reason"] = "manual"
    service.catalog.question_previews.return_value = {"22": "Second", "23": "First"}
    result = service.round_inputs(ACTOR, "1", [ids[1], ids[0], ids[1], ids[2], str(uuid4())])
    assert {r["trajectory_id"]: r["question_preview"] for r in result["items"]} == {
        ids[0]: "First", ids[1]: "Second",
    }
    service.catalog.question_previews.assert_called_once_with("1", "u", {"22", "23"})


def test_round_inputs_never_reconstruct_deleted_messages(service):
    _, ids = setup_archive(service)
    service.catalog.question_previews.return_value = {}
    service._root_input = Mock()
    assert service.round_inputs(ACTOR, "1", ids)["items"][0]["question_preview"] is None
    service._root_input.assert_not_called()


def test_legacy_uses_only_the_verified_root_input(service):
    meta, ids = setup_archive(service)
    run = meta["runs"][0]
    run.pop("source_message_id")
    service.archive.opened = Mock(return_value=nullcontext((4, meta, run)))
    service.archive.body_directory = Mock(return_value=nullcontext())
    nodes = [
        {"id": "child", "kind": "agent", "_bodies": {"input": "wrong"}},
        {"id": "root", "kind": "agent", "_bodies": {"input": "correct"}},
    ]
    service._load_opened = Mock(return_value=(nodes, "root", {}))
    service._body = Mock(return_value={"text": "correct"})
    assert service.round_inputs(ACTOR, "1", ids[:1])["items"] == [
        {"trajectory_id": ids[0], "question_preview": None, "input_preview": "correct"}
    ]
    assert service._body.call_args.args[4:7] == (nodes[1], "input", "correct")
    service.catalog.question_previews.assert_not_called()


def test_round_inputs_discard_data_after_cleanup_or_revocation(service):
    meta, ids = setup_archive(service)
    changed = deepcopy(meta)
    changed["cleanup_version"] += 1
    service.archive.manifest.side_effect = [meta, changed]
    with pytest.raises(QueryError, match="snapshot_reset"):
        service.round_inputs(ACTOR, "1", ids)
    service.catalog.actor_active.return_value = False
    with pytest.raises(QueryError):
        service.round_inputs(ACTOR, "1", ids)


@pytest.mark.parametrize("ids", [[], [str(uuid4())] * 11, ["invalid"]])
def test_round_input_page_bounds(service, ids):
    with pytest.raises((ValueError, QueryError)):
        service.round_inputs(ACTOR, "1", ids)
    service.archive.manifest.assert_not_called()

