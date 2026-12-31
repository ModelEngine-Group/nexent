// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { expect, it } from "vitest";
import { resolveArtifactDownload } from "@/app/newchat/utils/artifact-download";

const prefix = "workspace/user/run/outputs/";
const name = "采购清单_核算结果.csv";
const actual = prefix + name;
const wrong =
  "s3://nexent/" + prefix + encodeURIComponent("采购清单_核算结期.csv");
const files = [
  { name, object_name: actual },
  { name: "purchase.csv", object_name: prefix + "purchase.csv" },
];

it("uses the current message's uploaded key for a mistyped encoded link", () => {
  const url = resolveArtifactDownload(wrong, name, files);
  expect(decodeURIComponent(url!.split("?")[0])).toMatch(
    "/file/download/" + actual
  );
  expect(new URL(url!, "http://localhost").searchParams.get("filename")).toBe(
    name
  );
});

it("preserves exact keys and encodes special filename characters only once", () => {
  const filename = "A #%+.csv";
  const key = prefix + filename;
  const url = resolveArtifactDownload(
    "s3://nexent/" + prefix + encodeURIComponent(filename),
    "download",
    [{ name: filename, object_name: key }]
  );
  expect(url).toContain("/outputs/A%20%23%25%2B.csv?download=stream");
  expect(
    resolveArtifactDownload(
      "s3://nexent/" + prefix + "purchase.csv",
      name,
      files
    )
  ).toContain("/purchase.csv?");
});

it.each([
  "https://example.org/file",
  "s3://nexent/attachments/file",
  "s3://nexent/workspace/user/other/outputs/error.csv",
  "s3://nexent/workspace/user/run/outputs/../error.csv",
  "s3://nexent/workspace/user/run/outputs/%2Ferror.csv",
  "s3://nexent/workspace/user/run/outputs/%zz",
])("does not redirect unrelated or malformed links: %s", (href) => {
  expect(resolveArtifactDownload(href, name, files)).toBeUndefined();
});

it("does not guess an attachment when none matches or the label is ambiguous", () => {
  expect(resolveArtifactDownload(wrong, name, [])).toBeUndefined();
  expect(resolveArtifactDownload(wrong, "download", files)).toBeUndefined();
  expect(
    resolveArtifactDownload(wrong, name, [
      ...files,
      { name, object_name: prefix + "other.csv" },
    ])
  ).toBeUndefined();
});
