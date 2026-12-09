// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { expect, it } from "vitest";
import { diffSharedToolParams } from "@/app/agents/components/capability/tool/utils";
import type { ToolParam } from "@/types/agentConfig";

const original: ToolParam[] = [
  { name: "max_results", type: "number", required: false, value: 0 },
  { name: "image_filter", type: "boolean", required: false, value: true },
  { name: "tavily_api_key", type: "string", required: false, value: undefined },
];

it("sends only the change relative to the values read when opening the dialog", () => {
  const edited = original.map((param) =>
    param.name === "image_filter" ? { ...param, value: false } : param
  );
  expect(diffSharedToolParams(edited, original)).toEqual({ image_filter: false });
});

it("includes zero and explicit clears without resending a hidden credential", () => {
  const initial = original.map((param) =>
    param.name === "max_results" ? { ...param, value: 8 } : param
  );
  expect(diffSharedToolParams(original, initial)).toEqual({ max_results: 0 });
  const cleared = original.map((param) =>
    param.name === "max_results" ? { ...param, value: null } : param
  );
  expect(diffSharedToolParams(cleared, original)).toEqual({ max_results: null });
});
