# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Lazy process-local database ownership for system configuration."""

import logging
import os
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager

from dotenv import load_dotenv
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

logger = logging.getLogger(__name__)

CONFIGURATION_CONNECT_TIMEOUT_SECONDS = 5
CONFIGURATION_STATEMENT_TIMEOUT_MS = 15_000
CONFIGURATION_LOCK_TIMEOUT_MS = 5_000
CONFIGURATION_APPLICATION_NAME = "nexent-system-configuration"


def _connection_settings() -> dict[str, object]:
    """Read only the connection settings needed by this process.

    The configuration import command runs before the rest of the application is
    ready, so importing it must not trigger the eager validation of every
    backend environment variable. The import module validates managed values
    itself and falls back per key.
    """
    load_dotenv(override=False)
    return {
        "host": os.getenv("POSTGRES_HOST"),
        "user": os.getenv("POSTGRES_USER"),
        "password": os.getenv("NEXENT_POSTGRES_PASSWORD"),
        "database": os.getenv("POSTGRES_DB"),
        "port": os.getenv("POSTGRES_PORT"),
        "client_encoding": "utf8",
        "connect_timeout": CONFIGURATION_CONNECT_TIMEOUT_SECONDS,
        "options": (
            "-c "
            f"statement_timeout={CONFIGURATION_STATEMENT_TIMEOUT_MS} "
            f"-c lock_timeout={CONFIGURATION_LOCK_TIMEOUT_MS}"
        ),
        "application_name": os.getenv(
            "NEXENT_CONFIG_DATABASE_APPLICATION_NAME",
            CONFIGURATION_APPLICATION_NAME,
        ),
    }


class ConfigurationDatabase:
    """Create connections lazily and own their commit, rollback and disposal."""

    def __init__(self, session_factory: Callable[[], Session] | None = None) -> None:
        self._session_factory = session_factory
        self._engine = None
        self._lock = threading.Lock()

    def _get_session_factory(self) -> Callable[[], Session]:
        if self._session_factory is None:
            with self._lock:
                if self._session_factory is None:
                    self._engine = create_engine(
                        "postgresql://",
                        connect_args=_connection_settings(),
                        hide_parameters=True,
                        pool_pre_ping=True,
                        pool_timeout=30,
                    )
                    self._session_factory = sessionmaker(bind=self._engine)
        return self._session_factory

    @contextmanager
    def session(self) -> Iterator[Session]:
        session = self._get_session_factory()()
        try:
            yield session
            session.commit()
        except Exception:
            session.rollback()
            logger.error("System configuration database transaction failed")
            raise
        finally:
            session.close()

    def dispose(self) -> None:
        if self._engine is not None:
            self._engine.dispose()
            self._engine = None
            self._session_factory = None


configuration_database = ConfigurationDatabase()
