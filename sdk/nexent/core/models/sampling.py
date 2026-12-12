# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Compatibility imports for model adapters and existing callers."""

from nexent.core.sampling import (
    DEFAULT_TEMPERATURE as DEFAULT_TEMPERATURE,
    DEFAULT_TOP_P as DEFAULT_TOP_P,
    SAMPLING_FIELDS as SAMPLING_FIELDS,
    resolve_sampling as resolve_sampling,
    validate_sampling_value as validate_sampling_value,
    without_unset_sampling as without_unset_sampling,
)
