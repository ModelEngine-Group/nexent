# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Executable Management launcher retained for deployment command compatibility."""

import logging
import logging.config
import warnings

import uvicorn

from contracts.constants.environment import APP_VERSION


warnings.filterwarnings("ignore", category=UserWarning)

from dotenv import load_dotenv


load_dotenv()

from management.api.application import app
from backend.http.logging import (
    configure_elasticsearch_logging,
    get_uvicorn_logging_config,
)


def _logging_config():
    return get_uvicorn_logging_config(categories=["config"], interface_error_service="management")


logging.config.dictConfig(_logging_config())
configure_elasticsearch_logging()
logger = logging.getLogger("config")

def main():
    logger.info("Starting server initialization...")
    logger.info(f"APP version is: {APP_VERSION}")
    uvicorn.run(app, host="0.0.0.0", port=5010, log_level="info", log_config=_logging_config())


if __name__ == "__main__":
    main()
