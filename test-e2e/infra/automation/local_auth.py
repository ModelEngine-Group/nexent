# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Disposable PostgreSQL databases for native-auth HTTP and migration proofs."""

import os
import sys
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

import psycopg2
from psycopg2 import sql
from psycopg2.extensions import parse_dsn, make_dsn

from shared.postgres import run_migrations_for_engine

ROOT = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(ROOT), str(ROOT / "backend"), str(ROOT / "sdk")]


@contextmanager
def disposable_database():
    dsn = os.environ.get("NEXENT_AUTH_TEST_DSN")
    if not dsn:
        raise RuntimeError(
            "NEXENT_AUTH_TEST_DSN must identify an isolated PostgreSQL test instance"
        )
    name = "auth_test_" + uuid4().hex
    admin = psycopg2.connect(dsn)
    admin.autocommit = True
    try:
        with admin.cursor() as cursor:
            cursor.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
        params = parse_dsn(dsn)
        params["dbname"] = name
        yield make_dsn(**params)
    finally:
        with admin.cursor() as cursor:
            cursor.execute(
                sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(
                    sql.Identifier(name)
                )
            )
        admin.close()


def initialize_target(dsn):
    migrate_dsn(dsn)


def migrate_dsn(dsn, *, revision=None, replay=False, **options):
    """Prepare or upgrade an owned identity database with the full deployment chain."""
    from sqlalchemy import create_engine
    from sqlalchemy.engine import URL

    params = parse_dsn(dsn)
    engine = create_engine(URL.create(
        "postgresql+psycopg2", username=params.get("user"), password=params.get("password"),
        host=params.get("host"), port=int(params.get("port", 5432)), database=params["dbname"],
    ))
    try:
        return run_migrations_for_engine(engine, revision=revision, replay=replay, **options)
    finally:
        engine.dispose()


def migrate_connection(connection, *, revision=None, replay=False):
    """Commit fixture inputs before the external production migration process reads them."""
    connection.commit()
    return migrate_dsn(connection_dsn(connection), revision=revision, replay=replay)


def connection_dsn(connection):
    """Keep the driver's live password in memory; connection.dsn masks it."""
    return make_dsn(connection.dsn, password=connection.info.password)


def prepare_legacy(dsn, *, keep_system_identity=False):
    """Use the complete last pre-account release, then seed only case-owned identities."""
    migrate_dsn(dsn, revision="v2.8.5")
    if not keep_system_identity:
        with psycopg2.connect(dsn) as connection, connection.cursor() as cursor:
            cursor.execute("DELETE FROM nexent.user_tenant_t WHERE user_id='user_id' AND tenant_id='tenant_id'")
