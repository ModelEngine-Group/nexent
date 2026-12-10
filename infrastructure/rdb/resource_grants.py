# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Mapping for the resource grant table defined by the permission migration."""

from sqlalchemy import Column, Integer, String

from infrastructure.rdb.base import SCHEMA, TableBase


class ResourceGrant(TableBase):
    __tablename__ = "resource_grant_t"
    __table_args__ = {"schema": SCHEMA}

    grant_id = Column(Integer, primary_key=True)
    tenant_id = Column(String(100), nullable=False)
    resource_type = Column(String(30), nullable=False)
    resource_id = Column(String(128), nullable=False)
    scope = Column(String(20), nullable=False)
    group_id = Column(Integer)
    action = Column(String(30), nullable=False)
