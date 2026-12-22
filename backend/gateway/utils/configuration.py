# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Gateway's sole environment reader, independent of backend business settings."""

import math
import os
import re
from dataclasses import dataclass, field

from gateway.utils.origin import HttpOrigin


@dataclass(frozen=True)
class GatewaySettings:
    host: str = "0.0.0.0"
    port: int = 5013
    management_url: str = "http://localhost:5010"
    runtime_url: str = "http://localhost:5014"
    # Retired logical alias kept for deployment compatibility: the snapshot
    # records the service that owns each route. This URL is retained for
    # compatibility with older deployment configuration.
    northbound_url: str = "http://localhost:5010"
    ops_url: str = "http://localhost:5016"
    auth_enabled: bool = True
    jwt_secret: str = field(default="", repr=False)
    jwt_issuer: str = "nexent"
    signing_secret: str = field(default="", repr=False)
    deployment_version: str = "full"
    default_user_id: str = "user_id"
    default_tenant_id: str = "tenant_id"
    db_host: str = "localhost"
    db_port: int = 5432
    db_name: str = "nexent"
    db_user: str = "root"
    db_password: str = field(default="", repr=False)
    db_pool_size: int = 8
    db_timeout: float = 5.0
    nb_excluded_capabilities: tuple = ()
    log_dir: str = ""
    log_rotation_interval: int = 1
    log_max_bytes: int = 50 * 1024 * 1024
    log_backup_count: int = 30
    web_base_path: str = ""
    web_scheme: str = "http"
    auth_cookie_secure: bool = True
    web_public_origin: HttpOrigin | None = None

    def __post_init__(self):
        if self.web_base_path and not re.fullmatch(r"(?:/[a-zA-Z0-9._~-]+)+", self.web_base_path):
            raise ValueError("NEXT_PUBLIC_BASE_PATH must be a normalized URL path prefix")
        if any(part in {".", ".."} for part in self.web_base_path.split("/")):
            raise ValueError("NEXT_PUBLIC_BASE_PATH cannot contain dot segments")
        if self.web_scheme not in {"http", "https"}:
            raise ValueError("Browser entry scheme must be HTTP or HTTPS")
        if type(self.port) is not int or not 1 <= self.port <= 65535:
            raise ValueError("GATEWAY_PORT must be an integer between 1 and 65535")
        if type(self.log_rotation_interval) is not int or self.log_rotation_interval < 1:
            raise ValueError("LOG_ROTATION_INTERVAL must be a positive integer")
        if not self.host.strip() or not self.jwt_issuer.strip():
            raise ValueError("Gateway host and JWT issuer must be nonempty")
        if type(self.auth_enabled) is not bool:
            raise ValueError("GATEWAY_AUTH_ENABLED must be true or false")
        if self.deployment_version not in {"full", "speed"}:
            raise ValueError("DEPLOYMENT_VERSION must be full or speed")
        if type(self.db_port) is not int or not 1 <= self.db_port <= 65535:
            raise ValueError("POSTGRES_PORT must be between 1 and 65535")
        if type(self.db_pool_size) is not int or not 1 <= self.db_pool_size <= 64:
            raise ValueError("Gateway database pool size must be between 1 and 64")
        if type(self.db_timeout) not in (int, float) or not math.isfinite(self.db_timeout) or not 0 < self.db_timeout <= 60:
            raise ValueError("Gateway database timeout must be finite and between 0 and 60 seconds")

    def database_options(self):
        if not all(isinstance(value, str) and value.strip() for value in
                   (self.db_host, self.db_name, self.db_user, self.db_password)):
            raise ValueError("Gateway database host, name, user and password are required")
        return dict(host=self.db_host, port=self.db_port, database=self.db_name, user=self.db_user,
                    password=self.db_password, max_size=self.db_pool_size, timeout=self.db_timeout)

    @property
    def is_speed_mode(self):
        return self.deployment_version == "speed"

    def signing_key(self):
        from permission.identity.protocol import derive_signing_key

        return derive_signing_key(self.jwt_secret, self.signing_secret)


def load_settings(environ=None):
    """Read injected environment only; local callers may provide a mapping."""
    values = os.environ if environ is None else environ
    flag = values.get("GATEWAY_AUTH_ENABLED", "true").lower()
    if flag not in {"true", "false"}:
        raise ValueError("GATEWAY_AUTH_ENABLED must be true or false")
    try:
        port = int(values.get("GATEWAY_PORT", "5013"))
    except (TypeError, ValueError) as exc:
        raise ValueError("GATEWAY_PORT must be an integer between 1 and 65535") from exc
    management = values.get("GATEWAY_MANAGEMENT_URL", "http://localhost:5010").rstrip("/")
    prefix = values.get("NEXT_PUBLIC_BASE_PATH", "").strip()
    https_mode = values.get("NEXENT_HTTPS_MODE", "disabled") or "disabled"
    if https_mode not in {"disabled", "self-signed", "custom"}:
        raise ValueError("Invalid NEXENT_HTTPS_MODE")
    origin = values.get("NEXENT_WEB_PUBLIC_ORIGIN", "")
    try:
        public_origin = HttpOrigin.parse(origin) if origin else None
    except ValueError as exc:
        raise ValueError("NEXENT_WEB_PUBLIC_ORIGIN must be an HTTP or HTTPS origin without a path") from exc
    # The public entry may use HTTPS even when the outer proxy forwards over HTTP.
    https_entry = https_mode != "disabled" or (public_origin is not None and public_origin.scheme == "https")
    return GatewaySettings(
        host=values.get("GATEWAY_HOST", "0.0.0.0"), port=port,
        management_url=management,
        runtime_url=values.get("GATEWAY_RUNTIME_URL", "http://localhost:5014").rstrip("/"),
        northbound_url=values.get("GATEWAY_NORTHBOUND_URL", management).rstrip("/"),
        ops_url=values.get("GATEWAY_OPS_URL", "http://localhost:5016").rstrip("/"),
        web_base_path="" if prefix == "/" else prefix,
        web_scheme="http" if https_mode == "disabled" else "https",
        web_public_origin=public_origin,
        auth_cookie_secure=https_entry or values.get("NEXENT_AUTH_COOKIE_SECURE", "true") != "false",
        auth_enabled=flag == "true", jwt_secret=values.get("JWT_SECRET", ""),
        jwt_issuer=values.get("JWT_ISSUER", "nexent"),
        signing_secret=values.get("GATEWAY_SIGNING_SECRET", ""),
        deployment_version=values.get("DEPLOYMENT_VERSION", "full"),
        db_host=(values.get("POSTGRES_HOST") or "localhost"),
        db_port=int((values.get("POSTGRES_PORT") or "5432")),
        db_name=(values.get("POSTGRES_DB") or "nexent"),
        db_user=(values.get("POSTGRES_USER") or "root"),
        db_password=values.get("NEXENT_POSTGRES_PASSWORD", ""),
        nb_excluded_capabilities=tuple(
            item.strip()
            for item in values.get("GATEWAY_NB_EXCLUDED_CAPABILITIES", "").split(",")
            if item.strip()
        ),
        log_dir=values.get("GATEWAY_LOG_DIR", "").strip(),
        log_rotation_interval=int(values.get("LOG_ROTATION_INTERVAL", GatewaySettings.log_rotation_interval)),
        log_max_bytes=int(values.get("LOG_MAX_BYTES", GatewaySettings.log_max_bytes)),
        log_backup_count=int(values.get("LOG_BACKUP_COUNT", GatewaySettings.log_backup_count)),
    )
