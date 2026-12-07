# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Apply MCP catalog visibility rules to tenant-scoped server records."""


def filter_visible_mcp_records(records: list[dict], user_id: str, user_groups: list[str]) -> list[dict]:
    filtered_records = []
    for record in records:
        # NULL group_ids means public (backward compatible with pre-PR data)
        if record.get("group_ids") is None:
            filtered_records.append(record)
            continue
        record_group_ids = (record.get("group_ids") or "").strip()
        # User can see MCPs they created
        if str(record.get("created_by") or record.get("user_id") or "") == user_id:
            filtered_records.append(record)
            continue
        # User can see MCPs where they belong to at least one allowed group
        if user_groups:
            allowed = [g.strip() for g in record_group_ids.split(",") if g.strip()]
            if any(g in allowed for g in user_groups):
                # Hide PRIVATE MCPs from non-creator group members (like agent behavior)
                ingroup_perm = (record.get("ingroup_permission") or "").upper()
                if ingroup_perm == "PRIVATE":
                    continue
                filtered_records.append(record)
                continue
    return filtered_records
