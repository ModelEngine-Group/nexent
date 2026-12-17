// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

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

