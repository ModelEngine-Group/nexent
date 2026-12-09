# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Select the tenant and trusted package pairs enabled for official Skill rollout."""

from contracts.constants import environment
from infrastructure.official_skill_packages import OFFICIAL_SINGLE_TOOL_PACKAGES


def _in_scope(scope: str, tenant_id: str, package_name: str | None) -> bool:
    if not tenant_id or not isinstance(package_name, str) or package_name not in OFFICIAL_SINGLE_TOOL_PACKAGES:
        return False
    if scope.strip() == "*":
        return True
    allowed = (f"{tenant_id}/{package_name}", f"{tenant_id}/*")
    return any(entry.strip() in allowed for entry in scope.split(","))


def shared_write_enabled(tenant_id: str, package_name: str | None) -> bool:
    return _in_scope(environment.OFFICIAL_SKILL_SHARED_WRITE_SCOPE, tenant_id, package_name)


def recommendation_preferred(tenant_id: str, package_name: str | None) -> bool:
    return shared_write_enabled(tenant_id, package_name) and _in_scope(
        environment.OFFICIAL_SKILL_RECOMMENDATION_SCOPE, tenant_id, package_name,
    )
