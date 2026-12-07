# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Read published evaluator versions available to a trial's tenant."""

from infrastructure.rdb.client import get_db_session
from infrastructure.rdb.evaluation_ownership import Evaluator


def read_published_trial_evaluators(evaluator_ids: list[int], tenant_id: str) -> dict[int, dict]:
    with get_db_session() as session:
        rows = session.query(
            Evaluator.evaluator_id, Evaluator.name, Evaluator.evaluator_type, Evaluator.prompt, Evaluator.code,
        ).filter(
            Evaluator.evaluator_id.in_(evaluator_ids),
            Evaluator.tenant_id.in_([tenant_id, ""]),
            Evaluator.status == "PUBLISHED",
        ).all()
        visible = {
            row.evaluator_id: {
                "name": row.name, "evaluator_type": row.evaluator_type, "prompt": row.prompt, "code": row.code,
            }
            for row in rows
        }
    return {evaluator_id: visible[evaluator_id] for evaluator_id in evaluator_ids if evaluator_id in visible}
