# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Request-scoped model checks. Only the encrypted envelope travels over HTTP."""

import base64
import hmac
from typing import Annotated, Literal

from cryptography.fernet import Fernet, InvalidToken
from pydantic import BaseModel, ConfigDict, Field, JsonValue, PositiveInt


class ProbeFields(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)


class ConnectionProbe(ProbeFields):
    kind: Literal["connection"] = "connection"
    model_name: str
    model_type: Literal["embedding", "multi_embedding", "rerank", "vlm", "vlm2", "vlm3", "vlm4", "stt", "tts"]
    model_base_url: str
    model_api_key: str | None = Field(repr=False)
    ssl_verify: bool = True
    model_factory: str | None = None
    model_appid: str | None = None
    access_token: str | None = Field(None, repr=False)
    display_name: str | None = None
    timeout_seconds: float | None = None
    temperature: float | None = None
    top_p: float | None = None
    extra_params: dict[str, JsonValue] | None = Field(None, repr=False)


class DimensionProbe(ProbeFields):
    kind: Literal["dimension"] = "dimension"
    model_name: str
    model_type: Literal["embedding", "multi_embedding"]
    model_base_url: str
    model_api_key: str | None = Field(repr=False)
    ssl_verify: bool
    model_factory: str | None = None
    timeout_seconds: float | None = None
    extra_params: dict[str, JsonValue] | None = Field(None, repr=False)


class ProfileProbe(ProbeFields):
    kind: Literal["profile"] = "profile"
    profile: dict[str, JsonValue] = Field(repr=False)
    key: str | None = Field(repr=False)
    http_headers: dict[str, str] = Field(repr=False)


class ProbeResult(ProbeFields):
    ok: bool
    dimension: PositiveInt | None = None
    error: dict[str, JsonValue] | None = None


class ProbeRequest(ProbeFields):
    user_id: str
    tenant_id: str
    check: Annotated[ConnectionProbe | DimensionProbe | ProfileProbe, Field(discriminator="kind")]


def _cipher(secret: str) -> Fernet:
    if not secret:
        raise ValueError("Missing AgentOS secret")
    key = hmac.digest(secret.encode(), b"nexent/agentos/model-probe/v1", "sha256")
    return Fernet(base64.urlsafe_b64encode(key))


class SealedProbe(ProbeFields):
    token: str = Field(repr=False)

    @classmethod
    def seal(cls, check, actor, secret):
        request = ProbeRequest(user_id=actor.user_id, tenant_id=actor.tenant_id, check=check)
        return cls(token=_cipher(secret).encrypt(request.model_dump_json().encode()).decode("ascii"))

    def open(self, actor, secret):
        try:
            request = ProbeRequest.model_validate_json(_cipher(secret).decrypt(self.token, ttl=180))
        except (InvalidToken, ValueError):
            raise ValueError("Invalid model probe") from None
        if (request.user_id, request.tenant_id) != (actor.user_id, actor.tenant_id):
            raise ValueError("Invalid model probe scope")
        return request.check
