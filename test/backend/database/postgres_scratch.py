# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Scratch databases on the PostgreSQL server named by the POSTGRES_* environment variables.

Shared by the tests that opt in to a real server with RUN_POSTGRES_INTEGRATION=1.
Each scratch database is created for one test and dropped afterwards, so
nothing in an existing database is read or changed. A caller must close its
connections before leaving the context, because a database in use cannot be
dropped.
"""
import os
import uuid
from contextlib import contextmanager


def connection_settings(dbname):
    """Connection parameters for one database of the test server."""
    return {
        "host": os.environ["POSTGRES_HOST"],
        "port": os.environ["POSTGRES_PORT"],
        "user": os.environ["POSTGRES_USER"],
        "password": os.environ.get("NEXENT_POSTGRES_PASSWORD"),
        "dbname": dbname,
    }


@contextmanager
def scratch_database(prefix="nexent_ut"):
    """Create an empty database of its own and yield the settings to reach it."""
    import psycopg2  # Only the opted-in tests need the driver

    name = f"{prefix}_{uuid.uuid4().hex[:12]}"
    admin = psycopg2.connect(**connection_settings(os.environ["POSTGRES_DB"]))
    admin.autocommit = True
    try:
        with admin.cursor() as cursor:
            cursor.execute(f'CREATE DATABASE "{name}"')
        yield connection_settings(name)
    finally:
        with admin.cursor() as cursor:
            cursor.execute(f'DROP DATABASE IF EXISTS "{name}"')
        admin.close()
