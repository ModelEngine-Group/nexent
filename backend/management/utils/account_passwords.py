# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Native password hashing and explicitly bounded legacy bcrypt verification."""

import base64
import hashlib
import hmac
import re
import secrets
import string

import bcrypt

_BCRYPT = re.compile(r"^\$2[aby]\$(0[4-9]|1[0-6])\$[./A-Za-z0-9]{53}$")
_MAX_PASSWORD_BYTES = 1024


def hash_password(password: str) -> str:
    raw = password.encode("utf-8")
    if not raw or len(raw) > _MAX_PASSWORD_BYTES:
        raise ValueError("Password must contain between 1 and 1024 UTF-8 bytes")
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(raw, salt=salt, n=16384, r=8, p=1, dklen=32)
    return (
        "scrypt$16384$8$1$"
        + base64.b64encode(salt).decode()
        + "$"
        + base64.b64encode(digest).decode()
    )


def password_scheme(encoded: str) -> str:
    if _BCRYPT.fullmatch(encoded or ""):
        return "bcrypt"
    if (encoded or "").startswith("scrypt$16384$8$1$"):
        parts = encoded.split("$")
        if len(parts) == 6:
            try:
                if (
                    len(base64.b64decode(parts[4], validate=True)) == 16
                    and len(base64.b64decode(parts[5], validate=True)) == 32
                ):
                    return "scrypt"
            except ValueError:
                pass
    raise ValueError("Unsupported password hash format")


def verify_password(password: str, encoded: str) -> bool:
    raw = password.encode("utf-8")
    if not raw or len(raw) > _MAX_PASSWORD_BYTES:
        return False
    try:
        if password_scheme(encoded) == "bcrypt":
            # Historical bcrypt credentials used the first 72 bytes.
            return bcrypt.checkpw(raw[:72], encoded.encode("ascii"))
        parts = encoded.split("$")
        digest = hashlib.scrypt(
            raw, salt=base64.b64decode(parts[4]), n=16384, r=8, p=1, dklen=32
        )
        return hmac.compare_digest(digest, base64.b64decode(parts[5]))
    except (ValueError, TypeError, UnicodeError):
        return False


def generate_temporary_password() -> str:
    """Generate a password compatible with the local password policy."""
    groups = (string.ascii_uppercase, string.ascii_lowercase, string.digits, "-_!@")
    password = [secrets.choice(group) for group in groups]
    password.extend(secrets.choice("".join(groups)) for _ in range(16 - len(groups)))
    secrets.SystemRandom().shuffle(password)
    return "".join(password)


def verify_login_password(account: dict | None, password: str) -> bool:
    # Do password work even for unknown accounts to reduce user enumeration.
    encoded = account.get("password_hash") if account else None
    if not encoded:
        encoded = hash_password("invalid-account-placeholder")
    valid = verify_password(password, encoded)
    return bool(account and valid and account["password_login_enabled"] and account["email_confirmed_at"])


def validate_password_strength(password: str) -> bool:
    """Validate password meets minimum security requirements.

    Args:
        password: The password to validate.

    Returns:
        True if password meets requirements, False otherwise.
    """
    if len(password) < 8 or len(password.encode("utf-8")) > 1024:
        return False
    has_upper = any(c.isupper() for c in password)
    has_lower = any(c.islower() for c in password)
    has_digit = any(c.isdigit() for c in password)
    return has_upper and has_lower and has_digit
