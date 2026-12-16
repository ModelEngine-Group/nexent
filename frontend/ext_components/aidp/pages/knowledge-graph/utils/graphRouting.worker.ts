// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { createEdgeRouter, type RoutingInput } from "./graphRouting";

const route = createEdgeRouter<RoutingInput["edges"][number]>();
self.onmessage = ({
  data,
}: MessageEvent<RoutingInput & { revision: number }>) => {
  const routes = route(data.edges, data, data.ids);
  self.postMessage({ revision: data.revision, routes });
};
