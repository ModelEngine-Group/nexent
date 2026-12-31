# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Issue and verify purpose-bound administrator password reset proofs."""

from datetime import UTC, datetime, timedelta

import jwt

from contracts.errors.exceptions import ForbiddenError

RESET_PROOF_AUDIENCE = "nexent-admin-password-reset"
INVALID_RESET_PROOF = "Password reset verification expired or was already used"


def issue_reset_proof(
    signing_key: bytes, actor_id: str, target_id: str, session_id: str | None,
    actor_version: int, target_version: int,
) -> str:
    return jwt.encode({
        "aud": RESET_PROOF_AUDIENCE,
        "exp": datetime.now(UTC) + timedelta(minutes=5),
        "sub": actor_id,
        "sid": session_id,
        "target": target_id,
        "actor_ver": actor_version,
        "target_ver": target_version,
    }, signing_key, algorithm="HS256")


def verify_reset_proof(
    signing_key: bytes, proof: str, actor_id: str, target_id: str, session_id: str | None,
) -> dict:
    try:
        claims = jwt.decode(proof, signing_key, audience=RESET_PROOF_AUDIENCE, algorithms=["HS256"],
                            options={"require": ["aud", "exp", "sub", "target", "actor_ver", "target_ver"]})
    except jwt.InvalidTokenError:
        raise ForbiddenError(INVALID_RESET_PROOF) from None
    if claims["sub"] != actor_id or claims["target"] != target_id or claims.get("sid") != session_id:
        raise ForbiddenError(INVALID_RESET_PROOF)
    return claims
