# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Persist proxy acknowledgments that cover the lifetime of local forwarding leases."""

from sqlalchemy import text

from infrastructure.system_configuration.database import configuration_database
from infrastructure.system_configuration.repository import SystemConfigurationRepository

PROXY_LEASE_SECONDS = 12


class PolicySuperseded(ValueError):
    """The locked authority has advanced past the proposed receipt."""

    def __init__(self, version: int):
        self.version = version
        super().__init__("Sandbox allowlist changed before proxy acknowledgment")


def acknowledge_proxy_policy(owner_id: str, version: int) -> None:
    repository = SystemConfigurationRepository()
    with configuration_database.session() as session:
        # Serialize the version check with Ops updates. The database receipt outlives
        # the local lease, which started before entering this transaction.
        repository.lock_configuration(session)
        current = repository.load_sandbox_allowlist(session).version
        if current > version:
            raise PolicySuperseded(current)
        if current != version:
            raise ValueError("Sandbox allowlist changed before proxy acknowledgment")
        session.execute(text("""
            DELETE FROM nexent.sys_sandbox_proxy_lease_t
            WHERE expires_at <= clock_timestamp()
        """))
        receipt = session.execute(text("""
            INSERT INTO nexent.sys_sandbox_proxy_lease_t (owner_id, policy_version, expires_at)
            VALUES (:owner, :version, clock_timestamp() + make_interval(secs => :lease))
            ON CONFLICT (owner_id) DO UPDATE SET policy_version = EXCLUDED.policy_version,
                expires_at = EXCLUDED.expires_at, update_time = CURRENT_TIMESTAMP, delete_flag = 'N'
            WHERE nexent.sys_sandbox_proxy_lease_t.delete_flag = 'N'
        """), {"owner": owner_id, "version": version, "lease": PROXY_LEASE_SECONDS})
        if receipt.rowcount != 1:
            raise ValueError("Stopped Runtime cannot renew its sandbox proxy lease")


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
        SELECT DISTINCT policy_version FROM nexent.sys_sandbox_proxy_lease_t
        WHERE delete_flag = 'N' AND expires_at > clock_timestamp()
    """)).all()
    return desired_version if versions == [desired_version] else None
