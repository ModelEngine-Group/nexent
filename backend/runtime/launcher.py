# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
import logging
import logging.config
import warnings

import uvicorn

from contracts.constants.environment import APP_VERSION


warnings.filterwarnings("ignore", category=UserWarning)

from dotenv import load_dotenv


load_dotenv()

from runtime.api.application import app
from infrastructure.web.logging import (
    configure_elasticsearch_logging,
    get_uvicorn_logging_config,
)


def _logging_config():
    return get_uvicorn_logging_config(categories=["runtime", "model_call"], interface_error_service="runtime")


logging.config.dictConfig(_logging_config())
configure_elasticsearch_logging()
logger = logging.getLogger("runtime")

def main():
    logger.info("Starting server initialization...")
    logger.info(f"APP version is: {APP_VERSION}")
    uvicorn.run(app, host="0.0.0.0", port=5014, log_level="info", log_config=_logging_config())


if __name__ == "__main__":
    main()
