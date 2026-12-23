// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { routeEdges, type RoutingInput } from "./graphRouting";

self.onmessage = ({ data }: MessageEvent<RoutingInput>) => {
  self.postMessage(routeEdges(data.edges, data));
};
