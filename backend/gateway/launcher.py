# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Executable Gateway launcher with service-local configuration and logging."""

import logging
import logging.config
from copy import deepcopy
from pathlib import Path

import uvicorn
from uvicorn.config import LOGGING_CONFIG

from infrastructure.web.rotating_file_handler import SequencedHybridRotatingFileHandler
from gateway.application import create_gateway_app
from gateway.configuration import GatewaySettings, load_settings


LOG_FORMAT = "%(asctime)s %(levelname)s %(name)s %(message)s"


def configure_logging(settings: GatewaySettings) -> None:
    """Keep the console streams and optionally add a shared rotating file."""
    config = deepcopy(LOGGING_CONFIG)
    config.setdefault("filters", {})["gateway_access"] = {"()": "gateway.access_log.GatewayAccessFilter"}
    config["formatters"]["access"]["fmt"] += " request_id=%(gateway_request_id)s elapsed_ms=%(gateway_elapsed_ms)s"
    for name in ("uvicorn.access", "uvicorn.error"):
        config["loggers"][name]["filters"] = ["gateway_access"]
    # HTTPX's per-request INFO record includes the original query parameters.
    config["loggers"]["httpx"] = {"level": "WARNING", "propagate": True}
    config["formatters"]["gateway"] = {"format": LOG_FORMAT}
    config["handlers"]["gateway"] = {
        "class": "logging.StreamHandler",
        "formatter": "gateway",
        "stream": "ext://sys.stderr",
    }
    config["root"] = {"handlers": ["gateway"], "level": "INFO"}
    logging.config.dictConfig(config)

    if not settings.log_dir:
        return

    try:
        directory = Path(settings.log_dir)
        directory.mkdir(parents=True, exist_ok=True)
        handler = SequencedHybridRotatingFileHandler(
            directory / "nexent_gateway.log", when="midnight", interval=settings.log_rotation_interval,
            maxBytes=settings.log_max_bytes, backupCount=settings.log_backup_count, encoding="utf-8",
        )
    except OSError as exc:
        logging.getLogger("gateway").warning("Unable to initialize Gateway file logging at %s: %s", settings.log_dir, exc)
        return
    handler.setFormatter(logging.Formatter(LOG_FORMAT))
    # These loggers are the termination points for application and server records.
    for name in (None, "uvicorn", "uvicorn.access"):
        logging.getLogger(name).addHandler(handler)


def main():
    settings = load_settings()
    if settings.auth_enabled:
        settings.signing_key()
    configure_logging(settings)
    logging.getLogger("gateway").info("Starting Gateway on %s:%s", settings.host, settings.port)
    uvicorn.run(create_gateway_app(settings=settings), host=settings.host, port=settings.port,
                log_config=None, log_level="info", proxy_headers=False)


if __name__ == "__main__":
    main()
