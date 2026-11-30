# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Docker log rotation for containers created by the SDK."""

from docker.types import LogConfig


def bounded_docker_log_config() -> LogConfig:
    """Limit container stdout and stderr to three rotating 10 MB log files."""
    return LogConfig(type=LogConfig.types.JSON, config={"max-size": "10m", "max-file": "3"})
