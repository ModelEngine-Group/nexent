# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
import logging
import logging.config
import os
from logging.handlers import TimedRotatingFileHandler
from pathlib import Path

from contracts.constants.environment import IS_DEBUG, LOG_BACKUP_COUNT, LOG_DIR, LOG_LEVEL, LOG_MAX_BYTES, LOG_ROTATION_INTERVAL


class ColorFormatter(logging.Formatter):
    COLOR_MAP = {
        "WARNING": "\033[33m",  # Yellow
        "ERROR": "\033[31m",  # Red
        "CRITICAL": "\033[41m",  # Red background
    }
    RESET = "\033[0m"

    def format(self, record):
        color = self.COLOR_MAP.get(record.levelname, "")
        message = super().format(record)
        if color:
            message = f"{color}{message}{self.RESET}"
        return message


class HybridRotatingFileHandler(TimedRotatingFileHandler):
    """A handler that rotates on both time and size, whichever comes first.

    Rotation is triggered when EITHER:
      - The configured interval (LOG_ROTATION_INTERVAL days at midnight) has elapsed, OR
      - The current file exceeds LOG_MAX_BYTES.

    This avoids the common issue where a large log file grows unbounded between
    two rotation time windows.
    """

    def __init__(
        self,
        filename: str | Path,
        interval: int = 1,
        backupCount: int = 0,
        maxBytes: int = 0,
        **kwargs,
    ):
        self._max_bytes = maxBytes
        super().__init__(filename, interval=interval, backupCount=backupCount, **kwargs)

    def shouldRollover(self, record: logging.LogRecord) -> int:
        """Return > 0 if rollover needed, 0 otherwise."""
        # Check time-based rollover first (inherited from TimedRotatingFileHandler)
        time_check = super().shouldRollover(record)
        if time_check:
            return time_check

        # Check size-based rollover
        if self._max_bytes <= 0:
            return 0

        try:
            pos = self.stream.tell()
            if pos >= self._max_bytes:
                return 1
        except Exception:
            pass

        return 0

    def doRollover(self):
        self.mode = "a"
        super().doRollover()


# Dedicated category for model runtime logs (nexent_model_call.log).
MODEL_CALL_CATEGORY = "model_call"

# Logger names of the SDK model layer routed to the model_call file. Names are
# kept exactly as defined in the SDK (no rename); routing binds these loggers
# to the model_call file handler directly via the logconfig "loggers" section
# (dictConfig) or explicit handler binding (configure_logging), with
# propagate=False so the records never reach the per-service category files.
# Levels are left untouched (NOTSET) so they follow the root LOG_LEVEL; the
# model-body records in the SDK are logged at INFO for that reason.
MODEL_CALL_LOGGERS = (
    "openai_llm",
    "openai_long_context_model",
    "nexent.core.models.openai_vlm",
    "nexent.core.models.ali_stt_model",
    "nexent.core.models.ali_tts_model",
    "volc_stt_model",
    "volc_tts_model",
    # Namespace for model-scoped loggers added on top (e.g. model_call.core_agent).
    "model_call",
)


def _make_file_handler(category: str) -> logging.Handler:
    """Create a hybrid time+size rotating file handler for a given category.

    Rotation is triggered when EITHER:
      - The configured interval (LOG_ROTATION_INTERVAL days at midnight) has elapsed, OR
      - The current file exceeds LOG_MAX_BYTES.

    The log file lives at: {LOG_DIR}/{category}/nexent_{category}.log
    """
    log_dir = Path(LOG_DIR)
    category_dir = log_dir / category
    category_dir.mkdir(parents=True, exist_ok=True)
    log_path = category_dir / f"nexent_{category}.log"

    handler: logging.Handler = HybridRotatingFileHandler(
        log_path,
        when="midnight",
        interval=LOG_ROTATION_INTERVAL,
        backupCount=LOG_BACKUP_COUNT,
        maxBytes=LOG_MAX_BYTES,
        encoding="utf-8",
    )

    # File format (no color, machine-parseable)
    fmt = "%(asctime)s  %(levelname)-8s  %(name)-25s  %(message)s"
    handler.setFormatter(logging.Formatter(fmt, datefmt="%Y-%m-%d %H:%M:%S"))
    return handler


def _make_console_handler() -> logging.Handler:
    """Create a console handler with color formatting."""
    handler = logging.StreamHandler()
    handler.setFormatter(
        ColorFormatter("[%(asctime)s %(levelname)-1s %(name)-1s] %(message)s", datefmt="%H:%M:%S")
    )
    return handler


def _bind_model_call_loggers(console_handler: logging.Handler, model_file_handler: logging.Handler):
    """Bind model-layer loggers to the model_call file handler.

    Every whitelisted logger receives the console + model_call file handlers
    and stops propagating, so its records never reach the root handlers (they
    would otherwise be written into the service category file as well). The
    console instance is shared with root, keeping docker logs behaviour
    unchanged (model records still appear on stdout, exactly once). Levels are
    left untouched so the whitelisted loggers follow the root LOG_LEVEL.
    """
    for name in MODEL_CALL_LOGGERS:
        named_logger = logging.getLogger(name)
        named_logger.handlers.clear()
        named_logger.addHandler(console_handler)
        named_logger.addHandler(model_file_handler)
        named_logger.propagate = False


def _unbind_model_call_loggers():
    """Undo _bind_model_call_loggers (used when model_call is not configured)."""
    for name in MODEL_CALL_LOGGERS:
        named_logger = logging.getLogger(name)
        for handler in list(named_logger.handlers):
            named_logger.removeHandler(handler)
        named_logger.propagate = True
        # Defensive reset: restore root-level inheritance even if the level was
        # touched elsewhere while the loggers were bound.
        named_logger.setLevel(logging.NOTSET)


def configure_logging(level: int | None = None, categories: list[str] | None = None):
    """Configure root logger with console + file handlers.

    Args:
        level: Log level for the root logger. If None, the effective level is
            computed as DEBUG when IS_DEBUG=true, otherwise LOG_LEVEL.
        categories: List of log categories to create file handlers for.
                    Defaults to the standard Nexent categories.
    """
    if categories is None:
        categories = ["config", "runtime", "northbound", "data_process", "model_call"]

    if level is None:
        level = logging.DEBUG if IS_DEBUG else getattr(logging, LOG_LEVEL, logging.INFO)

    root_logger = logging.getLogger()
    root_logger.handlers.clear()

    # One console instance shared between root and the model_call loggers so
    # every record is printed exactly once.
    console_handler = _make_console_handler()
    root_logger.addHandler(console_handler)

    # The model_call file handler is bound ONLY to the whitelisted loggers
    # below — never to root, otherwise every non-model record flowing through
    # root would leak into the model file.
    model_file_handler = None
    for cat in categories:
        handler = _make_file_handler(cat)
        if cat == MODEL_CALL_CATEGORY:
            model_file_handler = handler
        else:
            root_logger.addHandler(handler)

    if model_file_handler is not None:
        _bind_model_call_loggers(console_handler, model_file_handler)
    else:
        _unbind_model_call_loggers()

    root_logger.setLevel(level)


def get_uvicorn_logging_config(
    categories: list[str] | None = None, *, interface_error_service: str | None = None,
) -> dict:
    """Return a dict-compatible logging config for uvicorn's log_config parameter.

    This config mirrors configure_logging(): console (color) + one file handler per
    category.  Pass this dict to uvicorn.run(..., log_config=get_uvicorn_logging_config())
    and call logging.config.dictConfig(config) yourself before starting uvicorn.
    A service that makes interface requests can enable its dedicated error files
    by passing its name as interface_error_service.
    """
    if categories is None:
        categories = ["config", "runtime", "northbound", "data_process", "model_call"]

    effective_level = "DEBUG" if IS_DEBUG else LOG_LEVEL
    level = effective_level  # string: "DEBUG" or "INFO"

    # --- Console handler (color, stdout) ---
    console_handler: dict[str, object] = {
        "class": "logging.StreamHandler",
        "level": level,
        "formatter": "color",
        "stream": "ext://sys.stdout",
    }

    def file_handler(log_path: Path, handler_level: str, *, delay: bool = False) -> dict[str, object]:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        return {
            "class": f"{__name__}.HybridRotatingFileHandler",
            "level": handler_level,
            "formatter": "plain",
            "filename": str(log_path),
            "when": "midnight",
            "interval": LOG_ROTATION_INTERVAL,
            "backupCount": LOG_BACKUP_COUNT,
            "maxBytes": LOG_MAX_BYTES,
            "encoding": "utf-8",
            "delay": delay,
        }

    log_dir = Path(LOG_DIR)
    handlers = {"console": console_handler}
    for cat in categories:
        handlers[f"file_{cat}"] = file_handler(log_dir / cat / f"nexent_{cat}.log", level)

    # --- Formatters ---
    formatters: dict[str, object] = {
        "color": {
            "()": f"{__name__}.ColorFormatter",
            "format": "[%(asctime)s %(levelname)-1s %(name)-1s] %(message)s",
            "datefmt": "%H:%M:%S",
        },
        "plain": {
            "format": "%(asctime)s  %(levelname)-8s  %(name)-25s  %(message)s",
            "datefmt": "%Y-%m-%d %H:%M:%S",
        },
    }

    # --- Root logger: console + all file handlers except model_call ---
    # file_model_call is instantiated below but bound only to the whitelisted
    # loggers in the "loggers" section — never to root — so non-model records
    # cannot leak into the model file.
    root_handler_names = ["console"] + [
        f"file_{cat}" for cat in categories if cat != MODEL_CALL_CATEGORY
    ]
    config: dict[str, object] = {
        "version": 1,
        "disable_existing_loggers": False,
        "formatters": formatters,
        "handlers": handlers,
        "root": {"level": level, "handlers": root_handler_names},
    }

    # Keep raw diagnostic data out of stdout and the general service logs.
    # Management and Runtime own different files on the shared log volume.
    loggers = {}
    if interface_error_service is not None:
        for name in ("agentos", "storageInterface"):
            handler_name = f"file_error_{name}"
            handlers[handler_name] = file_handler(
                log_dir / "error" / name / f"nexent_{interface_error_service}.log",
                "ERROR",
                delay=True,
            )
            loggers[f"interface_errors.{name}"] = {
                "level": "ERROR",
                "handlers": [handler_name],
                "propagate": False,
            }

    # --- Model-layer routing: bind whitelisted loggers to the model_call file ---
    # propagate=False keeps their records out of the service category files;
    # console is attached as well so stdout behaviour stays unchanged. Levels
    # are not set here: the whitelisted loggers inherit the root LOG_LEVEL, so
    # model-body records must be logged at INFO to reach the file at INFO.
    if MODEL_CALL_CATEGORY in categories:
        loggers.update({
            name: {"handlers": ["console", "file_model_call"], "propagate": False}
            for name in MODEL_CALL_LOGGERS
        })
    if loggers:
        config["loggers"] = loggers
    return config


def configure_elasticsearch_logging():
    """Configure logging for Elasticsearch client to reduce verbosity."""
    logging.getLogger("elastic_transport.transport").setLevel(logging.WARNING)
    logging.getLogger("elasticsearch.trace").setLevel(logging.WARNING)
    logging.getLogger("httpx").setLevel(logging.WARNING)
