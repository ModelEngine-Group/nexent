# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Read existing trace keys and session positions under the target set lock."""

from sqlalchemy import select

from contracts.errors.codes import ErrorCode
from contracts.errors.exceptions import AppException
from management.db.evaluation.models import EvaluationSet, EvaluationSetCase


def target_cases(session, tenant_id: str, set_id: int, *, lock=False):
    from management.db.evaluation.sets import public_set

    target = select(EvaluationSet).where(
        public_set(),
        EvaluationSet.tenant_id == tenant_id, EvaluationSet.evaluation_set_id == set_id,
        EvaluationSet.delete_flag == "N",
    )
    record = session.scalar(target.with_for_update() if lock else target)
    if record is None:
        raise AppException(ErrorCode.COMMON_RESOURCE_NOT_FOUND, "Evaluation set not found")
    c = EvaluationSetCase
    rows = session.execute(select(c.source_ref, c.session_id, c.turn_order).where(
        c.tenant_id == tenant_id, c.evaluation_set_id == set_id, c.delete_flag == "N",
    )).all()
    return record, rows


def insert_reviewed(session, target, cases, start: int, user_id: str):
    records = [
        EvaluationSetCase(
            evaluation_set_id=target.evaluation_set_id, tenant_id=target.tenant_id, order_no=index,
            created_by=user_id, updated_by=user_id, **case,
        )
        for index, case in enumerate(cases, start=start)
    ]
    session.add_all(records)
    target.case_count = start + len(records)
    target.updated_by = user_id
    session.flush()
    return [case.evaluation_set_case_id for case in records]
