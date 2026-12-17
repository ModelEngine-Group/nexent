// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { useState, useEffect } from "react";
import { fetchTools } from "@/services/agentConfigService";
import log from "@/lib/logger";

export interface LocalTool {
  id: string;
  name: string;
  origin_name?: string;
  description: string;
  description_zh?: string;
  source?: string;
  initParams: any[];
  inputs?: string;
  category?: string;
}

