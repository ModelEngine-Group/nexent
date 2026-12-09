# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Protect Workbench mount credentials in storage and project them for callers."""

from copy import deepcopy
from urllib.parse import urlsplit

from infrastructure.local_tool_overrides import open_tool_overrides, seal_tool_overrides
from infrastructure.shared_tool_configuration import _sensitive


_REFERENCE = "_workbench_mount_credentials"
_MASK = "********"


def conversation_mount_scope(user_id, conversation_id):
    return ("workbench-conversation", None if user_id is None else str(user_id), conversation_id)


def _has_secret(name, value):
    if value is None or value == "" or value == _MASK:
        return False
    if _sensitive(name):
        return True
    if isinstance(value, dict):
        return any(_has_secret(key, item) for key, item in value.items())
    if isinstance(value, list):
        return any(_has_secret(name, item) for item in value)
    if isinstance(value, str) and "://" in value:
        try:
            url = urlsplit(value)
            return bool(url.username or url.password or url.query or url.fragment)
        except ValueError:
            return True
    return False


def has_workbench_credentials(config):
    return any(
        any(_has_secret(name, value) for name, value in mount.get("config_values", {}).items())
        for mount in (config or {}).get("skill_mounts", [])
    )


def _scope(scope, mount):
    if None in scope:
        raise ValueError("Workbench credential scope is incomplete")
    return (*scope, mount["skill_id"])


def protect_workbench_config(config, scope, *, previous=None):
    """Seal sensitive values and keep stable ciphertext for identical settings."""
    result = deepcopy(config)
    previous_mounts = {mount["skill_id"]: mount.get("config_values", {})
                       for mount in (previous or {}).get("skill_mounts", [])}
    for mount in (result or {}).get("skill_mounts", []):
        values = mount.get("config_values", {})
        if _REFERENCE in values:
            raise ValueError("Workbench credential references are server-managed")
        secrets = {name: value for name, value in values.items() if _has_secret(name, value)}
        if not secrets:
            continue
        identity = _scope(scope, mount)
        previous_ref = previous_mounts.get(mount["skill_id"], {}).get(_REFERENCE)
        if previous_ref is None or open_tool_overrides(previous_ref, identity) != secrets:
            previous_ref = seal_tool_overrides(identity, secrets)
        values.update(dict.fromkeys(secrets, _MASK))
        values[_REFERENCE] = previous_ref
    return result


def open_workbench_config(config, scope):
    """Restore credentials after the caller has authorized the stored declaration."""
    result = deepcopy(config)
    for mount in (result or {}).get("skill_mounts", []):
        values = mount.get("config_values", {})
        reference = values.pop(_REFERENCE, None)
        if reference is not None:
            if not isinstance(reference, str):
                raise ValueError("Invalid Workbench credential reference")
            secrets = open_tool_overrides(reference, _scope(scope, mount))
            if any(values.get(name) != _MASK for name in secrets):
                raise ValueError("Workbench credential fields do not match their reference")
            values.update(secrets)
    return result


def public_workbench_config(config):
    """Mask credentials in sealed declarations and older plaintext records."""
    if not isinstance(config, dict):
        return None
    result = deepcopy(config)
    mounts = result.get("skill_mounts")
    if not isinstance(mounts, list):
        if "skill_mounts" in result:
            result["skill_mounts"] = []
        return result
    result["skill_mounts"] = [mount for mount in mounts if isinstance(mount, dict)]
    for mount in result["skill_mounts"]:
        values = mount.get("config_values")
        if not isinstance(values, dict):
            mount.pop("config_values", None)
            continue
        values.pop(_REFERENCE, None)
        for name, value in values.items():
            if _has_secret(name, value):
                values[name] = _MASK
    return result


def prepare_workbench_config_input(requested, stored, scope):
    """Interpret masks from the public response as retained credentials."""
    current = open_workbench_config(stored, scope)
    if requested is None:
        return current
    result = deepcopy(requested)
    previous = {mount["skill_id"]: mount.get("config_values", {})
                for mount in (current or {}).get("skill_mounts", [])}
    for mount in result.get("skill_mounts", []):
        values = mount.get("config_values", {})
        if _REFERENCE in values:
            raise ValueError("Workbench credential references are server-managed")
        stored_values = previous.get(mount["skill_id"], {})
        for name in [key for key, value in values.items() if value == _MASK]:
            earlier = stored_values.get(name)
            if _has_secret(name, earlier):
                values[name] = earlier
            elif _sensitive(name):
                del values[name]
    return result
