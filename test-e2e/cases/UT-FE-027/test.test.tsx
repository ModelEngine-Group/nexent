// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { describe, expect, it, vi } from "vitest";

import { validateFileType } from "@/services/uploadService";
import { aidpUploadTransport } from "@/ext_components/aidp/shared/services/aidpUploadCenterAdapter";

const t = ((key: string) => key) as any;

describe("D1 frontend functional components and state reducers", () => {
  it("UT-FE-027 separates valid, invalid and oversized upload files", () => {
    const valid = new File(["text"], "case.md", { type: "text/markdown" });
    const invalid = new File(["bin"], "case.exe", { type: "application/octet-stream" });
    const toast = { error: vi.fn() };
    expect(validateFileType(valid, t, toast)).toBe(true);
    expect(validateFileType(invalid, t, toast)).toBe(false);
    const exact = new File(["x"], "exact.pdf");
    Object.defineProperty(exact, "size", { value: 1024 ** 3 });
    const oversized = new File(["x"], "large.pdf");
    Object.defineProperty(oversized, "size", { value: 1024 ** 3 + 1 });
    expect(aidpUploadTransport.validateFiles!([
      { id: "exact", file: exact, relativePath: exact.name },
    ]).failures).toEqual([]);
    const result = aidpUploadTransport.validateFiles!([
      { id: "valid", file: valid, relativePath: valid.name },
      { id: "invalid", file: invalid, relativePath: invalid.name },
      { id: "large", file: oversized, relativePath: oversized.name },
    ]);
    expect(result.failures).toEqual([
      expect.objectContaining({ fileId: "invalid", reasonKey: "uploadCenter.validation.invalidType" }),
      expect.objectContaining({ fileId: "large", reasonKey: "uploadCenter.validation.fileTooLarge" }),
    ]);
  });
});
