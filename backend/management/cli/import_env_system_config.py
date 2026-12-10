# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Import managed values already changed in the environment into the database.

The import never blocks service startup. A failure leaves every key unmigrated
so the next start retries, and the service continues with the stored database
values.
"""

import logging
import os
import sys
import threading

from infrastructure.system_configuration.database import configuration_database
from infrastructure.system_configuration.env_import import import_environment_values

logger = logging.getLogger(__name__)

IMPORT_DEADLINE_SECONDS = 60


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


def main() -> int:
    """Run the import once and always let the service start afterwards."""
    logging.basicConfig(level=logging.INFO)
    watchdog = threading.Timer(IMPORT_DEADLINE_SECONDS, _leave_on_deadline)
    watchdog.daemon = True
    watchdog.start()
    try:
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
