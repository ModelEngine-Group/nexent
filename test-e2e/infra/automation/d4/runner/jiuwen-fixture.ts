// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { execFileSync } from "node:child_process";
import { join } from "node:path";

export function copyJiuwenFixture(caseId: string, container: string, target: string) {
  const root = join(process.env.NEXENT_REPO!, "test-e2e");
  execFileSync(process.env.FIXED_TEST_PYTHON || "python3", [
    join(root, "infra/automation/jiuwen_probe.py"),
    join(root, "cases", caseId, "fixture.py"),
    container,
    target,
  ], { timeout: 40000 });
}
