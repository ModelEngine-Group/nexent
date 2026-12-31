# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Report active model features linked to registered automated D1-D5 cases."""

import json
from datetime import date

from report_ownership import load_rules, route
from test_asset_lib import discover_documents, feature_index, render_issues, repository_root


def model_links(features, cases, rules):
    """Count each active feature once, respecting case-level ownership overrides."""
    domain = rules["domains"]["model"]["label"]
    links = {
        fid: set()
        for fid, feature in features.items()
        if feature["status"] == "active"
        and route({"case_id": "", "feature_id": fid}, feature, rules)["domain"] == domain
    }
    for case in cases:
        fid = case["feature_id"]
        if (
            fid in links
            and case["stage"] in {"D1", "D2", "D3", "D4", "D5"}
            and case["status"] == "active"
            and case["automation"] == "automated"
            and (case.get("execution") or {}).get("implementations")
            and route(case, features[fid], rules)["domain"] == domain
        ):
            links[fid].add(case["case_id"])
    return links


def main():
    root = repository_root()
    features, _, issues = feature_index(discover_documents(root, "features"))
    if issues:
        raise SystemExit(render_issues(root, issues))
    registry = root / "test-e2e/infra/generated/registry.json"
    cases = json.loads(registry.read_text(encoding="utf-8"))["cases"]
    links = model_links(features, cases, load_rules(root))
    if not links:
        raise SystemExit("模型管理责任域中没有启用的功能，无法计算关联率。")

    total = len(links)
    linked = sum(bool(ids) for ids in links.values())
    print("=" * 68)
    print(f"Nexent  |  模型管理  |  DT 自动化用例关联统计  |  {date.today()}")
    print("=" * 68)
    print(f"功能用例关联覆盖率    {linked / total:.2%}  ({linked}/{total})")
    print(f"启用功能总数          {total}")
    print(f"已关联自动化用例      {linked} 项功能")


if __name__ == "__main__":
    main()
