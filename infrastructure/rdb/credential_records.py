# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

from sqlalchemy import TIMESTAMP, Column, Index, Integer, Sequence, String

from infrastructure.rdb.base import SCHEMA, TableBase


class UserTokenInfo(TableBase):
    """
    User token (AK/SK) information table
    """
    __tablename__ = "user_token_info_t"
    __table_args__ = (
        Index("ux_user_token_access_key", "access_key", unique=True),
        Index("ix_user_token_user_active", "user_id", "delete_flag"),
        {"schema": SCHEMA},
    )

    token_id = Column(Integer, Sequence("user_token_info_t_token_id_seq", schema=SCHEMA),
                      primary_key=True, nullable=False, doc="Token ID, unique primary key")
    access_key = Column(String(100), nullable=False, doc="Access Key (AK)")
    user_id = Column(String(100), nullable=False,
                     doc="User ID who owns this token")


class UserCasSession(TableBase):
    __tablename__ = "user_cas_session_t"
    __table_args__ = (
        Index("ix_user_cas_session_session_id", "session_id"),
        Index("ix_user_cas_session_user_id", "user_id"),
        Index("ix_user_cas_session_cas_user_id", "cas_user_id"),
        {"schema": SCHEMA},
    )

    cas_session_id = Column(
        Integer,
        Sequence("user_cas_session_t_cas_session_id_seq", schema=SCHEMA),
        primary_key=True,
        nullable=False,
        doc="CAS session record ID",
    )
    session_id = Column(String(100), nullable=False, unique=True, doc="JWT session ID")
    user_id = Column(String(100), nullable=False, doc="Platform user UUID")
    cas_user_id = Column(String(200), nullable=False, doc="User ID from CAS")
    cas_session_index = Column(String(500), doc="CAS SessionIndex or service ticket")
    status = Column(String(30), nullable=False, default="active", doc="active/revoked")
    expires_at = Column(TIMESTAMP(timezone=False), nullable=False, doc="Session expiration time")
    revoked_at = Column(TIMESTAMP(timezone=False), doc="Revocation time")
