# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Read-only session and API key lookups for service authentication."""

from datetime import UTC, datetime
from typing import Any, Dict, Optional

from sqlalchemy import text

from contracts.constants.constants import CAS_SESSION_ACTIVE
from infrastructure.rdb.client import get_db_session
from infrastructure.rdb.credential_records import UserCasSession, UserTokenInfo


def is_cas_session_active(session_id: str) -> bool:
    if not session_id:
        return False
    with get_db_session() as session:
        result = (
            session.query(UserCasSession)
            .filter(
                UserCasSession.session_id == session_id,
                UserCasSession.status == CAS_SESSION_ACTIVE,
                UserCasSession.expires_at > datetime.now(),
                UserCasSession.delete_flag == "N",
            )
            .first()
        )
        return result is not None


def is_local_session_active(session_id: str, user_id: str) -> bool:
    with get_db_session() as db:
        return bool(db.execute(text("""
            SELECT 1 FROM nexent.user_local_session_t
            WHERE session_id = :sid AND user_id = :uid AND revoked_at IS NULL AND delete_flag = 'N'
                AND idle_expires_at > :now AND absolute_expires_at > :now
        """), {"sid": session_id, "uid": user_id, "now": datetime.now(UTC).replace(tzinfo=None)}).scalar())


def get_token_by_access_key(access_key: str) -> Optional[Dict[str, Any]]:
    """Get a token by its access key.

    Args:
        access_key: The access key to query.

    Returns:
        Token information dict if found and active, None otherwise.
    """
    with get_db_session() as session:
        token = (
            session.query(UserTokenInfo)
            .filter(UserTokenInfo.access_key == access_key, UserTokenInfo.delete_flag == "N")
            .first()
        )

        if token:
            return {
                "token_id": token.token_id,
                "access_key": token.access_key,
                "user_id": token.user_id,
                "delete_flag": token.delete_flag,
            }
        return None
