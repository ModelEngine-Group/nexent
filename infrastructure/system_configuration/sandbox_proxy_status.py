# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Distinguish potentially forwarding owners from current application receipts."""

from datetime import timedelta
from time import monotonic

from sqlalchemy import text

from infrastructure.system_configuration.database import configuration_database
from infrastructure.system_configuration.repository import SystemConfigurationRepository

PROXY_LEASE_SECONDS = 12


class PolicySuperseded(ValueError):
    """The locked authority has advanced past the proposed receipt."""

    def __init__(self, version: int):
        self.version = version
        super().__init__("Sandbox allowlist changed before proxy acknowledgment")


def _remaining(deadline: float) -> float:
    remaining = deadline - monotonic()
    if remaining <= 0:
        raise TimeoutError("Sandbox policy acknowledgment missed its forwarding deadline")
    return remaining


def acknowledge_proxy_policy(owner_id: str, version: int, *, deadline: float, complete: bool) -> None:
    _remaining(deadline)
    repository = SystemConfigurationRepository()
    with configuration_database.session() as session:
        # Sample DB time before measuring the remaining local budget. The return
        # trip, lock wait and commit delay can only shorten the proof of application.
        anchor = session.scalar(text("SELECT clock_timestamp()"))
        remaining = _remaining(deadline)
        until = anchor + timedelta(seconds=remaining)
        session.execute(text("SELECT set_config('statement_timeout', :timeout, true)"),
                        {"timeout": str(max(1, int(remaining * 1000)))})
        repository.lock_configuration(session)
        _remaining(deadline)
        current = repository.load_sandbox_allowlist(session).version
        if current > version:
            raise PolicySuperseded(current)
        if current != version:
            raise ValueError("Sandbox allowlist changed before proxy acknowledgment")
        session.execute(text("""
            DELETE FROM nexent.sys_sandbox_proxy_lease_t
            WHERE expires_at <= clock_timestamp()
        """))
        _remaining(deadline)
        # Keep observing a partially installed owner even when it cannot
        # confirm this revision. An expired proof must never hide a live owner.
        receipt = session.execute(text("""
            INSERT INTO nexent.sys_sandbox_proxy_lease_t (owner_id, policy_version, expires_at, confirmed_until)
            SELECT :owner, :version, clock_timestamp() + make_interval(secs => :lease),
                   CASE WHEN :complete THEN :until END
            WHERE clock_timestamp() < :until
            ON CONFLICT (owner_id) DO UPDATE SET policy_version = EXCLUDED.policy_version,
                confirmed_until = EXCLUDED.confirmed_until,
                expires_at = EXCLUDED.expires_at, update_time = CURRENT_TIMESTAMP, delete_flag = 'N'
            WHERE nexent.sys_sandbox_proxy_lease_t.delete_flag = 'N'
        """), {"owner": owner_id, "version": version, "lease": PROXY_LEASE_SECONDS,
               "until": until, "complete": complete})
        _remaining(deadline)
        if receipt.rowcount != 1:
            raise ValueError("Stopped or expired Runtime cannot renew its sandbox proxy lease")


def retire_proxy_policy(owner_id: str) -> None:
    with configuration_database.session() as session:
        SystemConfigurationRepository.lock_configuration(session)
        session.execute(text("""
            INSERT INTO nexent.sys_sandbox_proxy_lease_t (owner_id, policy_version, expires_at, delete_flag)
            VALUES (:owner, 0, clock_timestamp() + INTERVAL '1 minute', 'Y')
            ON CONFLICT (owner_id) DO UPDATE SET expires_at = EXCLUDED.expires_at,
                delete_flag = 'Y', update_time = CURRENT_TIMESTAMP
        """), {"owner": owner_id})


def effective_proxy_policy(session, desired_version: int) -> int | None:
    """Certify a revision only while every potentially forwarding owner agrees."""
    versions = session.scalars(text("""
        SELECT DISTINCT CASE WHEN confirmed_until > clock_timestamp() THEN policy_version END
        FROM nexent.sys_sandbox_proxy_lease_t
        WHERE delete_flag = 'N' AND expires_at > clock_timestamp()
    """)).all()
    return desired_version if versions == [desired_version] else None
