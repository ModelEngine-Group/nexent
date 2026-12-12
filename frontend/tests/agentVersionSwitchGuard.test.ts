// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";

const pagePath = new URL("../app/[locale]/agents/[agentId]/page.tsx", import.meta.url);

test("skips version detail loading while switching or when no version exists", async () => {
  const page = await readFile(pagePath, "utf8");

  assert.match(
    page,
    /const shouldFetchVersionDetail\s*=\s*!isRequestedAgentLoading\s*&&\s*currentVersionNo\s*>\s*0\s*;/
  );
  assert.match(
    page,
    /useAgentVersionDetail\(\s*currentAgentId,\s*currentVersionNo\s*\|\|\s*null,\s*shouldFetchVersionDetail\s*\)/
  );
});
