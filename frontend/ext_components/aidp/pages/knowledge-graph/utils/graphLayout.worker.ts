// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { layoutGraph, type LayoutInput } from "./graphLayout";

self.onmessage = ({ data }: MessageEvent<LayoutInput>) => {
  self.postMessage(layoutGraph(data.nodes, data.edges));
};
