# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Active account lookups shared by authentication and account management."""

from sqlalchemy import select

from contracts.errors.exceptions import AccountConflictError
from contracts.access.roles import normalize_roles
from infrastructure.rdb.account_record import UserAccount
from infrastructure.rdb.client import get_db_session
from infrastructure.rdb.orm import as_dict


def _account_dict(account):
    result = as_dict(account)
    roles = normalize_roles(result.get("user_roles"), allow_empty=True)
    result["roles"] = list(roles)
    result["user_role"] = roles[0] if roles else None
    # Existing HTTP/service contracts still expose the established email key.
    result["email"] = result.get("user_email")
    return result


def _one(statement, db_session=None):
    with get_db_session(db_session) as session:
        rows = session.execute(statement).scalars().all()
        if len(rows) > 1:
            raise AccountConflictError("Ambiguous account identity")
        return _account_dict(rows[0]) if rows else None


def get_account(user_id: str, db_session=None):
    return _one(
        select(UserAccount).where(UserAccount.user_id == user_id, UserAccount.delete_flag == "N"),
        db_session,
    )


def get_account_by_email(email: str, db_session=None):
    return _one(
        select(UserAccount).where(
            UserAccount.user_email == str(email).strip().lower(),
            UserAccount.delete_flag == "N",
        ),
        db_session,
    )
