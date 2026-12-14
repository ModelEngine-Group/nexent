# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

from sqlalchemy import (
    BigInteger,
    Column,
    Index,
    Integer,
    Sequence,
    String,
    Text,
)


from sqlalchemy.dialects.postgresql import JSONB


from infrastructure.rdb.evaluation_ownership import (
    AgentEvaluation as AgentEvaluation,
    AgentEvaluationCase as AgentEvaluationCase,
    Evaluator as Evaluator,
)
from management.db.base import SCHEMA, TableBase, _PRIMARY_KEY_DOC, _TENANT_ID_DOC


class EvaluationSet(TableBase):
    """Evaluation set metadata."""

    __tablename__ = "evaluation_set_t"
    __table_args__ = {"schema": SCHEMA}

    evaluation_set_id = Column(
        BigInteger,
        Sequence("evaluation_set_t_evaluation_set_id_seq", schema=SCHEMA),
        primary_key=True,
        nullable=False,
        doc=_PRIMARY_KEY_DOC,
    )

    tenant_id = Column(String(100), nullable=False, doc=_TENANT_ID_DOC)
    name = Column(String(255), nullable=False, doc="Evaluation set name")
    description = Column(Text, doc="Evaluation set description")

    source_filename = Column(String(255), doc="Original uploaded filename")
    case_count = Column(Integer, default=0, doc="Total number of cases")
    generation_status = Column(String(20), default="IDLE", doc="IDLE / GENERATING / DONE / FAILED")
    generation_progress = Column(Integer, default=0, doc="Generation progress 0-100")

    __table_args__ = (
        Index("ix_eval_set_tenant_id", "tenant_id"),
        Index("ix_eval_set_name", "tenant_id", "name"),
        {"schema": SCHEMA},
    )


class EvaluationSetCase(TableBase):
    """Evaluation cases belonging to a set."""

    __tablename__ = "evaluation_set_case_t"
    __table_args__ = {"schema": SCHEMA}

    evaluation_set_case_id = Column(
        BigInteger,
        Sequence("evaluation_set_case_t_evaluation_set_case_id_seq", schema=SCHEMA),
        primary_key=True,
        nullable=False,
        doc=_PRIMARY_KEY_DOC,
    )

    tenant_id = Column(String(100), nullable=False, doc=_TENANT_ID_DOC)
    evaluation_set_id = Column(BigInteger, nullable=False, doc="Evaluation set id")

    source_ref = Column(
        JSONB, nullable=True,
        comment="Reviewed trace reference with message and feedback revisions, execution IDs and reviewer",
    )
    case_id = Column(String(128), doc="External case_id from JSONL (optional)")

    inputs = Column(JSONB, nullable=False, doc="Case inputs JSON")
    label = Column(JSONB, nullable=False, doc="Case label JSON")

    order_no = Column(Integer, default=0, doc="Case order in the set")
    session_id = Column(String(128), nullable=True, doc="Multi-turn session identifier")
    turn_order = Column(Integer, default=0, doc="Turn order within a session (1-based)")

    __table_args__ = (
        Index("ix_eval_set_case_set_id", "evaluation_set_id"),
        Index("ix_eval_set_case_tenant_id", "tenant_id"),
        {"schema": SCHEMA},
    )


class EvaluationAnnotationSchema(TableBase):
    """Label/annotation template for evaluation cases."""

    __tablename__ = "evaluation_annotation_schema_t"
    __table_args__ = {"schema": SCHEMA}

    schema_id = Column(BigInteger, Sequence("evaluation_annotation_schema_t_schema_id_seq", schema=SCHEMA), primary_key=True, nullable=False)
    tenant_id = Column(String(100), nullable=False, default="")
    name = Column(String(50), nullable=False)
    description = Column(String(200))
    annotation_type = Column(String(20), nullable=False, default="classification", doc="classification/boolean/number/text")
    options = Column(JSONB, doc="For classification: [{\"label\":\"正确\"},...]")


class EvaluationAnnotation(TableBase):
    """Single annotation value for an evaluation case."""

    __tablename__ = "evaluation_annotation_t"
    __table_args__ = {"schema": SCHEMA}

    annotation_id = Column(BigInteger, Sequence("evaluation_annotation_t_annotation_id_seq", schema=SCHEMA), primary_key=True, nullable=False)
    tenant_id = Column(String(100), nullable=False, default="")
    agent_evaluation_id = Column(BigInteger, nullable=True, doc="Denormalized for efficient cascade-delete")
    case_id = Column(BigInteger, nullable=False)
    schema_id = Column(BigInteger, nullable=False)
    value = Column(Text)
