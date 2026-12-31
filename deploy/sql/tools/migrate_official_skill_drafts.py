# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Preview official Skill draft migration for one tenant.

Run python deploy/sql/tools/migrate_official_skill_drafts.py --tenant TENANT.
Add --apply --actor USER to write changes, or --rollback to preview restoration.
"""

import argparse
import json
import sys
from pathlib import Path

from sqlalchemy.exc import SQLAlchemyError

ROOT = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(ROOT / "backend"), str(ROOT / "sdk"), str(ROOT)]


def main():
    from infrastructure.official_skill_packages import OFFICIAL_EMAIL_PACKAGE, OFFICIAL_TOOL_PACKAGES
    from management.services.skill.draft_migration import run_draft_migration

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tenant", required=True)
    parser.add_argument("--agent-id", type=int, help="Limit the operation to one Agent draft")
    parser.add_argument("--package", choices=sorted(OFFICIAL_TOOL_PACKAGES))
    parser.add_argument("--archive-dir", type=Path, help="Bundled archive directory; defaults to the deployment setting")
    parser.add_argument("--apply", action="store_true", help="Write changes; default is a read-only preview")
    parser.add_argument("--actor", help="Audit identity required with --apply")
    parser.add_argument("--rollback", action="store_true", help="Restore legacy draft fields from the current Tool")
    args = parser.parse_args()
    if not args.tenant.strip() or (args.apply and not (args.actor or "").strip()):
        parser.error("--tenant must be non-empty and --apply requires a non-empty --actor")
    if args.agent_id is not None and args.agent_id <= 0:
        parser.error("--agent-id must be positive")
    if args.package == OFFICIAL_EMAIL_PACKAGE:
        parser.error("Email Skills require explicit operation selection in the Agent editor")
    scope = {"package": args.package, "apply": args.apply, "actor": args.actor,
             "archive_dir": args.archive_dir, "agent_id": args.agent_id}
    try:
        report = run_draft_migration(args.tenant, rollback=args.rollback, **scope)
    except SQLAlchemyError:
        print(json.dumps({"status": "blocked", "reason": "database_error"}))
        return 1
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return int(any(row["status"] == "blocked" for row in report["rows"]))


if __name__ == "__main__":
    raise SystemExit(main())
