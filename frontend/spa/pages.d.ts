// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

/// <reference types="vite/client" />

declare module "virtual:nexent-pages" {
  export const pageLoaders: Record<string, () => Promise<{ default: import("react").ComponentType }>>;
}
