// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { describe, expect, it } from "vitest";
import { getExplicitlyDeletedSkillFiles } from "@/lib/skillFileEdit";

describe("getExplicitlyDeletedSkillFiles", () => {
  it("does not infer deletion from files omitted by a generated draft", () => {
    expect(getExplicitlyDeletedSkillFiles([], ["SKILL.md"])).toEqual([]);
  });

  it("keeps explicitly deleted and renamed paths", () => {
    expect(
      getExplicitlyDeletedSkillFiles(
        ["scripts/run.py", "assets/logo.png", "scripts/run.py"],
        ["SKILL.md", "scripts/main.py"]
      )
    ).toEqual(["scripts/run.py", "assets/logo.png"]);
  });

  it("does not delete a path that was explicitly re-added", () => {
    expect(
      getExplicitlyDeletedSkillFiles(
        ["scripts/run.py"],
        ["SKILL.md", "scripts/run.py"]
      )
    ).toEqual([]);
  });
});
