# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Isolated password compatibility and source mapping regressions."""

from datetime import datetime
from uuid import uuid4

import bcrypt
import pytest

from management.utils.account_passwords import (
    hash_password,
    password_scheme,
    verify_password,
)
from deploy.sql.tools.supabase_to_postgres.migrate_docker import MigrationConflict, map_source_user


def source_user(**overrides):
    return dict(
        id=str(uuid4()),
        email="User@Example.com",
        encrypted_password=hash_password("OldPassword123"),
        created_at="2020-01-02T03:04:05Z",
        updated_at="2021-02-03T04:05:06Z",
        email_confirmed_at="2020-01-02T03:04:05Z",
        **overrides,
    )


def test_scrypt_salted_and_full_password_verified():
    first = hash_password("Password123")
    assert first != hash_password("Password123")
    assert password_scheme(first) == "scrypt"
    assert verify_password("Password123", first)
    assert not verify_password("Password124", first)
    assert "Password123" not in first


@pytest.mark.parametrize("prefix", ["2a", "2b", "2y"])
def test_imported_bcrypt_original_password_and_legacy_byte_limit(prefix):
    encoded = bcrypt.hashpw(b"LegacyPassword123", bcrypt.gensalt(rounds=4)).decode()
    encoded = "$" + prefix + encoded[3:]
    assert password_scheme(encoded) == "bcrypt"
    assert verify_password("LegacyPassword123", encoded)
    assert not verify_password("wrong", encoded)
    long_hash = bcrypt.hashpw(b"a" * 72, bcrypt.gensalt(rounds=4)).decode()
    assert verify_password("a" * 72 + "tail", long_hash)


@pytest.mark.parametrize("password", ["", "a" * 1025])
def test_password_byte_boundaries(password):
    with pytest.raises(ValueError):
        hash_password(password)
    assert not verify_password(password, hash_password("Valid123"))


@pytest.mark.parametrize(
    "encoded",
    [
        "plaintext",
        "$2b$31$" + "a" * 53,
        "scrypt$999999999$8$1$AAAA$AAAA",
        "scrypt$16384$8$1$?$?",
    ],
)
def test_malformed_or_unbounded_hashes_rejected(encoded):
    assert not verify_password("Password123", encoded)
    with pytest.raises(ValueError):
        password_scheme(encoded)
