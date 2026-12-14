# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Reusable release journey on an owned PostgreSQL fixture with a controlled object store."""

from contextlib import contextmanager
from io import BytesIO
from unittest.mock import patch

from infrastructure.rdb.client import get_db_session
from management.db.agent.version import query_agent_snapshot
from management.db.evolution import repository
from management.db.evolution.models import EvolutionAttempt, EvolutionCandidate, EvolutionTask
from management.db.models import (
    AgentEvaluation, AgentRelation, AgentVersion, EvaluationSet, ModelRecord, SkillInfo, SkillInstance, ToolInfo,
    ToolInstance,
)
from management.db.skill.repository import query_skill_instances_by_agent_id
from management.services.evolution import material, mutations, publication
from management.services.evolution.preflight import digest


def schema(engine):
    for model in (AgentVersion, AgentRelation, SkillInfo, SkillInstance, ToolInfo, ToolInstance,
                  EvaluationSet, AgentEvaluation, ModelRecord, EvolutionTask, EvolutionAttempt, EvolutionCandidate):
        model.__table__.create(engine, checkfirst=True)


@contextmanager
def object_store():
    objects = {}

    def save(content, key):
        objects[key] = content
        return True, key

    with patch.object(material, "upload_file_bytes", save), patch.object(
            material, "get_file_stream", lambda key: BytesIO(objects[key])):
        yield objects


def validated_candidates(user, tenant, agent_id, base_version, revisions, snapshot, *, selected=0, workbench=None, siblings=False):
    """Persist candidate lineage and matching successful stage reports before human approval."""
    target = (dict(kind="workbench_mount", **workbench) if workbench else
              dict(kind="agent_version", agent_id=agent_id, base_version=base_version))
    if not workbench:
        first_skill = next((d for changes in revisions for d in changes if d.get("skill_id")), None)
        if first_skill:
            target["binding_id"] = first_skill["binding_id"]
    frozen = {key: snapshot[key] for key in ("core", "runtime_build", "asset_digest")}
    frozen["dataset_ref"] = material.put(tenant, "dataset_ref", {"cases": snapshot["cases"]})
    with get_db_session() as session:
        task = repository.create(
            session, EvolutionTask, user, tenant, kind="online" if workbench else "offline", title="Controlled release",
            status="COMPLETED", agent_id=agent_id, base_version=base_version,
            conversation_id=(workbench or {}).get("conversation_id"), snapshot=frozen, max_rounds=3, batch_size=1,
        )
        ids = []
        for number, changes in enumerate(revisions, 1):
            accepted = (number - 1 == selected) if siblings else number <= 2
            attempt = repository.create(
                session, EvolutionAttempt, user, tenant, task_id=task.task_id, phase="FULL_EVAL", attempt_no=number,
                result="ACCEPTED" if accepted else "REJECTED", parent_id=ids[-1][0] if ids and not siblings else None,
                target_ids=[1], report_refs={},
            )
            candidate = repository.create(
                session, EvolutionCandidate, user, tenant, attempt_id=attempt.attempt_id,
                status="VALIDATED" if accepted else "REJECTED", content_digest=digest(changes),
                delta_ref=material.put(tenant, "delta", changes[-1]),
                cumulative_diff_ref=material.put(tenant, "cumulative", changes),
            )
            report = repository.create(
                session, AgentEvaluation, user, tenant, agent_id=agent_id, agent_version_no=base_version,
                evaluation_set_id=31, status="COMPLETED", evaluator_config={"evolution": dict(
                    task_id=task.task_id, attempt_id=attempt.attempt_id, candidate_id=candidate.candidate_id,
                    phase="FULL_EVAL",
                )},
            )
            attempt.report_refs = {"FULL_EVAL": report.agent_evaluation_id}
            candidate.validation = {"full": {"report_evaluation_id": report.agent_evaluation_id}, "destination": target}
            ids.append((candidate.candidate_id, {"content_digest": candidate.content_digest, "target": target}))
        task.selected_candidate_id = ids[selected][0]
        return task.task_id, ids


def read_version(user, tenant, agent_id, version):
    agent, tools, _ = query_agent_snapshot(agent_id, tenant, version)
    agent.update(tools=tools, skills=query_skill_instances_by_agent_id(agent_id, tenant, version))
    if version:
        publication.enrich_version(agent, agent_id, version, user, tenant)
    return agent


async def publish_candidate(engine, user, tenant, agent_id, base_version, change, *, snapshot, rejected=None):
    schema(engine)
    with object_store():
        revisions = [[rejected], [change]] if rejected else [[change]]
        task_id, candidates = validated_candidates(
            user, tenant, agent_id, base_version, revisions, snapshot, selected=len(revisions) - 1, siblings=True,
        )
        candidate_id, body = candidates[-1]
        result = await mutations.mutate(candidate_id, "approve", body, user, tenant)
        assert result["status"] == "APPROVED"
        release = await mutations.mutate(candidate_id, "publish", body, user, tenant)
        assert release["status"] == "PUBLISHED", release["release"]
        version = release["release"]["agent_version_no"]
        detail = read_version(user, tenant, agent_id, version)
        assert detail["evolution_source"] == {"task_id": task_id, "candidate_id": candidate_id}
        return dict(detail, agent_version_no=version)


async def restore_version(engine, user, tenant, agent_id, base_version):
    from management.services.agent.versions import rollback_version_impl

    restored = rollback_version_impl(agent_id, tenant, base_version)
    assert restored["version_no"] == base_version
    draft = read_version(user, tenant, agent_id, 0)
    assert draft["current_version_no"] == base_version
    return read_version(user, tenant, agent_id, base_version)
