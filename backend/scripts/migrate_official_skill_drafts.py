# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Verify historical installations or migrate one tenant's official Skill drafts."""

import argparse
import json
import sys
from pathlib import Path

from sqlalchemy.exc import SQLAlchemyError

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "backend"), str(ROOT / "sdk"), str(ROOT)]


def main():
    from infrastructure.official_skill_packages import OFFICIAL_EMAIL_PACKAGE, OFFICIAL_TOOL_PACKAGES
    from management.services.skill.draft_migration import run_draft_migration

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tenant", required=True)
    parser.add_argument("--package", choices=sorted(OFFICIAL_TOOL_PACKAGES))
    parser.add_argument("--archive-dir", type=Path, help="Bundled archive directory; defaults to the deployment setting")
    parser.add_argument("--apply", action="store_true", help="Write changes; default is a read-only preview")
    parser.add_argument("--actor", help="Audit identity required with --apply")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--rollback", action="store_true", help="Restore legacy draft fields from the current Tool")
    modes.add_argument("--repair-provenance", action="store_true", help="Verify a reviewed historical installation")
    parser.add_argument("--skill-id", type=int, help="Reviewed historical Skill ID for provenance repair")
    args = parser.parse_args()
    if not args.tenant.strip() or (args.apply and not (args.actor or "").strip()):
        parser.error("--tenant must be non-empty and --apply requires a non-empty --actor")
    if args.skill_id is not None and (not args.repair_provenance or args.skill_id < 1):
        parser.error("--skill-id requires --repair-provenance and a positive ID")
    if args.repair_provenance and args.apply and not (args.package and args.skill_id):
        parser.error("Provenance repair writes require --package and an independently reviewed --skill-id")
    if args.package == OFFICIAL_EMAIL_PACKAGE and not args.repair_provenance:
        parser.error("Email Skills require explicit operation selection in the Agent editor")
    scope = {"package": args.package, "apply": args.apply, "actor": args.actor, "archive_dir": args.archive_dir}
    try:
        if args.repair_provenance:
            from management.services.skill.provenance import run_provenance_repair

            report = run_provenance_repair(args.tenant, skill_id=args.skill_id, **scope)
        else:
            report = run_draft_migration(args.tenant, rollback=args.rollback, **scope)
    except SQLAlchemyError:
        print(json.dumps({"status": "blocked", "reason": "database_error"}))
        return 1
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return int(any(row["status"] == "blocked" for row in report["rows"]))


if __name__ == "__main__":
    raise SystemExit(main())
