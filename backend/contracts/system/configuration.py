# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Validation helpers for deployment configuration values."""

import ipaddress
import math
import re
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

_DNS_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")


class SandboxAllowlistRule(BaseModel):
    """An exact address and port pair authorized by a super administrator."""

    model_config = ConfigDict(extra="forbid", strict=True)
    type: Literal["domain", "ip"]
    address: str = Field(min_length=1, max_length=254)
    port: int = Field(ge=1, le=65535)
    remark: str | None = Field(default=None, max_length=256)

    @model_validator(mode="after")
    def normalize_address(self):
        address = self.address.strip().lower()
        if self.type == "ip":
            if "%" in address:
                raise ValueError("IP addresses must not include a scope identifier")
            try:
                parsed = ipaddress.ip_address(address)
            except ValueError as exc:
                raise ValueError("Enter an exact IP address") from exc
            if isinstance(parsed, ipaddress.IPv6Address) and parsed.ipv4_mapped is not None:
                parsed = parsed.ipv4_mapped
            if parsed.is_unspecified or parsed.is_loopback or parsed.is_link_local or parsed.is_multicast:
                raise ValueError("The IP address is prohibited")
            address = str(parsed)
        else:
            address = address.removesuffix(".")
            labels = address.split(".")
            if (
                len(address) > 253 or len(labels) < 2 or labels[-1].isdigit()
                or any(not _DNS_LABEL.fullmatch(label) for label in labels)
            ):
                raise ValueError("Enter an exact DNS domain")
            if address.endswith((".localhost", ".svc", ".svc.cluster.local")) or address == "kubernetes.default":
                raise ValueError("The DNS domain is prohibited")
        self.address = address
        return self


class SandboxAllowlist(BaseModel):
    """Authoritative desired rules and monotonically increasing revision."""

    model_config = ConfigDict(extra="forbid", strict=True)
    version: int = Field(default=0, ge=0)
    rules: list[SandboxAllowlistRule] = Field(default_factory=list, max_length=1000)

    @model_validator(mode="after")
    def reject_duplicates(self):
        if len({(rule.address, rule.port) for rule in self.rules}) != len(self.rules):
            raise ValueError("Duplicate sandbox allowlist address and port")
        return self


class SandboxAllowlistChange(BaseModel):
    """A single operation on the ordered policy identified by expected_version."""

    model_config = ConfigDict(extra="forbid", strict=True)
    expected_version: int = Field(ge=0)
    action: Literal["add", "update", "delete", "clear"]
    index: int | None = Field(default=None, ge=0, lt=1000)
    rule: SandboxAllowlistRule | None = None

    @model_validator(mode="after")
    def check_operation(self):
        if (self.index is not None) != (self.action in ("update", "delete")):
            raise ValueError("Only update and delete require a zero-based rule index")
        if (self.rule is not None) != (self.action in ("add", "update")):
            raise ValueError("Only add and update require a rule")
        return self


class SandboxAllowlistUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    expected_version: int = Field(ge=0)
    rules: list[SandboxAllowlistRule] = Field(max_length=1000)

    @model_validator(mode="after")
    def reject_duplicates(self):
        SandboxAllowlist(rules=self.rules)
        return self


def validate_deployment_version(value: str) -> str:
    """Reject retired authentication modes instead of silently enabling a bypass."""
    if value.strip().lower() == "speed":
        raise ValueError("The speed deployment mode has been retired; configure standard authentication")
    return value


def parse_positive_int(raw_value: object, name: str, default: int) -> int:
    """Parse a positive integer, falling back to ``default`` when unset."""
    value = default if raw_value is None else raw_value
    try:
        parsed = int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} must be a positive integer") from exc
    if parsed <= 0:
        raise ValueError(f"{name} must be a positive integer")
    return parsed


def parse_port(raw_value: object, name: str, default: int) -> int:
    """Parse a TCP port while keeping environment declarations assignment-only."""
    port = parse_positive_int(raw_value, name, default)
    if port > 65535:
        raise ValueError(f"{name} must be between 1 and 65535")
    return port


def parse_positive_float(raw_value: object, name: str, default: float) -> float:
    """Parse a finite positive float, falling back to ``default`` when unset."""
    value = default if raw_value is None else raw_value
    try:
        parsed = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} must be a positive number") from exc
    if not math.isfinite(parsed) or parsed <= 0:
        raise ValueError(f"{name} must be a positive number")
    return parsed


def parse_similarity_threshold(raw_value: object, name: str, default: float) -> float:
    """Parse a finite similarity threshold in the interval (0, 1]."""
    value = parse_positive_float(raw_value, name, default)
    if value > 1:
        raise ValueError(f"{name} must be at most 1")
    return value


def _parse_otlp_headers(headers_str: str) -> dict:
    """Parse OTLP headers string into dict. Format: 'key1=value1,key2=value2'"""
    if not headers_str:
        return {}
    headers = {}
    for pair in headers_str.split(","):
        if "=" in pair:
            key, value = pair.split("=", 1)
            headers[key.strip()] = value.strip()
    return headers


def _collect_version_candidates(version_file=None):
    """Build the ordered list of candidate paths to read ``APP_VERSION`` from.

    The order is: env override (test/script hook), the container image path,
    and finally the local repository root. Exposed as a separate function so
    tests can drive the resolver deterministically without monkey-patching
    ``pathlib.Path`` globally.
    """
    candidates = []
    override = version_file
    if override:
        candidates.append(Path(override))
    candidates.append(Path("/opt/nexent/VERSION"))
    # backend/contracts/system/configuration.py -> backend/contracts/system -> backend/contracts -> backend -> <repo-root>
    candidates.append(Path(__file__).resolve().parents[3] / "VERSION")
    return candidates


def _read_version_from(candidate):
    """Return the parsed version string from ``candidate`` or ``None``.

    Reads only the first non-blank line and strips surrounding whitespace.
    Returns ``None`` if the file is missing, unreadable, or its first line
    is empty after trimming.
    """
    try:
        if not candidate.is_file():
            return None
        first_line = candidate.read_text(encoding="utf-8").splitlines()
    except OSError:
        return None
    if not first_line:
        return None
    version = first_line[0].strip()
    return version or None


def _resolve_app_version(default: str = "v2.2.1", *, version_file=None) -> str:
    """Read the semantic app version from the VERSION file.

    Search order:
      1. Explicit ``APP_VERSION_FILE`` environment override (test/script hook).
      2. Container path ``/opt/nexent/VERSION`` (set by the runtime Dockerfile).
      3. ``<repo-root>/VERSION`` for local development, where ``<repo-root>`` is
         derived from this file's location (backend/contracts -> repo root).
      4. Hardcoded default as a last resort.
    """
    for candidate in _collect_version_candidates(version_file):
        version = _read_version_from(candidate)
        if version is not None:
            return version
    return default


class SystemConfigurationChangesRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    changes: dict[str, object] = Field(min_length=1, max_length=19)


class SystemConfigurationRecommendationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    key: str = Field(min_length=1, max_length=100)


def _require_positive(value, message):
    """Keep the established environment validation and error message."""
    if value <= 0:
        raise ValueError(message)
    return value


def _require_choice(value, choices, message):
    """Validate a fixed configuration vocabulary without reading the environment."""
    if value not in choices:
        raise ValueError(message)
    return value


def _build_otlp_headers(headers_str, authorization, x_api_key, langsmith_api_key, langsmith_project, langfuse_version):
    OTLP_HEADERS = _parse_otlp_headers(headers_str)
    if authorization:
        OTLP_HEADERS["Authorization"] = authorization
    if x_api_key:
        OTLP_HEADERS["x-api-key"] = x_api_key
    elif langsmith_api_key:
        OTLP_HEADERS["x-api-key"] = langsmith_api_key
    if langsmith_project:
        OTLP_HEADERS["Langsmith-Project"] = langsmith_project
    if langfuse_version:
        OTLP_HEADERS["x-langfuse-ingestion-version"] = langfuse_version


    return OTLP_HEADERS


def parse_agent_core(value: str) -> str:
    """Validate the deployment Core without reading process configuration."""
    core = value.strip().lower()
    if core not in {"smolagents", "jiuwen"}:
        raise ValueError("NEXENT_AGENT_CORE must be smolagents or jiuwen")
    return core
