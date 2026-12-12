# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Apply explicit per-Agent values to an immutable saved model outlet."""

from nexent.core.model_service.profiles.outlet_controls import ensure_outlet_parameter_rules
from nexent.core.model_service.profiles.parameter_schema import ParameterValidationError

from infrastructure.agent_model_overrides import bind_agent_model_profiles as bind_agent_model_profiles


def merge_agent_model_parameters(profile, entry):
    from nexent.core.model_service.profiles.runtime_parameters import merge_agent_parameters

    return merge_agent_parameters(profile, entry)


def _apply_agent_parameters(profile, entry):
    from nexent.core.model_service.profiles.parameter_rules import overlay_profile_parameters
    from nexent.core.model_service.profiles.request_parameters import overlay_extra_api_parameters

    resolved = overlay_profile_parameters(ensure_outlet_parameter_rules(profile), entry["parameter_values"], scope="outlet")
    if entry.get("custom_overrides") is not None:
        data = resolved.model_dump(mode="json")
        data["extra_api_parameters"] = overlay_extra_api_parameters(resolved, entry["custom_overrides"])
        resolved = resolved.__class__.model_validate(data)
    return resolved


def merge_runtime_model_parameters(profile, entry, preferences):
    from contracts.errors.exceptions import ModelOutletValidationError
    from nexent.core.model_service.profiles.runtime_parameters import merge_agent_parameters, merge_runtime_parameters

    merge_agent_parameters(profile, entry)
    try:
        return merge_runtime_parameters(profile, entry, preferences)
    except ParameterValidationError as error:
        raise ModelOutletValidationError(error.category, error.path) from None
