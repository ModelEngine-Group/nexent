// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { render } from "@testing-library/react";
import type { ReactElement } from "react";
import { MemoryRouter } from "react-router";

export function renderWithRouter(ui: ReactElement) {
  return render(ui, { wrapper: MemoryRouter });
}
