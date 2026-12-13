// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { fileURLToPath } from "node:url";

export const spaAliases = ["navigation", "image", "link", "dynamic"].map(
  (name) => ({
    find: new RegExp(`^next/${name}$`),
    replacement: fileURLToPath(new URL(`./${name}`, import.meta.url)),
  })
);

export const spaTestAliases = [
  ...spaAliases,
  {
    find: "virtual:nexent-pages",
    replacement: fileURLToPath(
      new URL("../tests/pageLoaders.ts", import.meta.url)
    ),
  },
];
