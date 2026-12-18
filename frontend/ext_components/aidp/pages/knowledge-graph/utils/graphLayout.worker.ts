// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { extendGraphLayout, type LayoutInput } from "./graphLayout";

self.onmessage = ({ data }: MessageEvent<LayoutInput>) => {
  self.postMessage(
    extendGraphLayout(data.previous, data.nodes, data.edges, data.preferredIds)
  );
};
