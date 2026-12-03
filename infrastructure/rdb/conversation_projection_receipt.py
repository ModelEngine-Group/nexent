# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Receipt persisted atomically with a conversation projection."""

from sqlalchemy import Column, Integer, String
from sqlalchemy.dialects.postgresql import JSONB

from infrastructure.rdb.base import SCHEMA, TableBase


class ConversationProjectionReceipt(TableBase):
    __tablename__ = "conversation_projection_receipt_t"
    __table_args__ = {"schema": SCHEMA}

    run_id = Column(String(32), primary_key=True, doc="Server-issued AgentOS run identifier.")
    message_id = Column(Integer, nullable=False, doc="Assistant message finalized by the run.")
    tenant_id = Column(String(100), nullable=False, doc="Tenant of the authorized projection actor.")
    payload_sha256 = Column(String(64), nullable=False, doc="Versioned digest of the submitted projection.")
    unit_ids = Column(JSONB, nullable=False, doc="Mapping of unit indexes to persisted unit identifiers.")
