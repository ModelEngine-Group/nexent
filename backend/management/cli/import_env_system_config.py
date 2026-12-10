# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Import managed values already changed in the environment into the database.

The import runs before the SQL migrations so its values reach the table before
the built-in defaults are seeded. It never blocks service startup: a failure
leaves the untouched rows for the next start, and the service continues with the
stored database values.
"""

import logging
import os
import sys
import threading
import time

from infrastructure.system_configuration.database import configuration_database
from infrastructure.system_configuration.env_import import import_environment_values
from sqlalchemy import text

logger = logging.getLogger(__name__)

IMPORT_DEADLINE_SECONDS = 60
# The launcher runs this command before the SQL runner, so it has to wait for
# PostgreSQL itself instead of relying on the runner's readiness probe.
DATABASE_WAIT_TIMEOUT_SECONDS = 120
DATABASE_RETRY_INTERVAL_SECONDS = 2


def _leave_on_deadline():
    """Leave immediately so a frozen database cannot hang startup.

    A signal handler cannot interrupt a blocking libpq call, so the deadline runs
    on its own thread. Unwinding is not safe either: the rollback would wait on
    the same stuck connection. Exiting drops it and PostgreSQL rolls the batch back.
    """
    logger.error(
        "System configuration environment import exceeded its deadline; "
        "the service starts and the import retries on the next start"
    )
    os._exit(0)


def _wait_for_database() -> None:
    """Wait until PostgreSQL accepts connections, then return.

    A fresh deployment can start this container before the database is ready.
    Giving up early would let the SQL seed write defaults over values the
    operator had already changed in the environment.
    """
    deadline = time.monotonic() + DATABASE_WAIT_TIMEOUT_SECONDS
    while True:
        try:
            with configuration_database.session() as session:
                session.execute(text("SELECT 1"))
            return
        except Exception:  # noqa: BLE001 - any connection failure is retried
            if time.monotonic() >= deadline:
                raise
            time.sleep(DATABASE_RETRY_INTERVAL_SECONDS)


def main() -> int:
    """Run the import once and always let the service start afterwards."""
    logging.basicConfig(level=logging.INFO)
    watchdog = threading.Timer(
        DATABASE_WAIT_TIMEOUT_SECONDS + IMPORT_DEADLINE_SECONDS, _leave_on_deadline
    )
    watchdog.daemon = True
    watchdog.start()
    try:
        _wait_for_database()
        with configuration_database.session() as session:
            written = import_environment_values(session)
    except Exception as error:  # noqa: BLE001 - startup must never be blocked
        logger.error(
            "System configuration environment import failed and will retry on the next start: %s",
            type(error).__name__,
        )
        return 0
    finally:
        watchdog.cancel()
    logger.info("System configuration environment import finished; %d values written", len(written))
    return 0


if __name__ == "__main__":
    sys.exit(main())
