// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { render, screen } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import { DocumentStatus } from "@/app/knowledges/components/document/DocumentStatus";
import { DOCUMENT_STATUS } from "@/const/knowledgeBase";

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (key: string) => key }),
}));

it("distinguishes a stopped ingestion service from ordinary queueing", () => {
  const status = DOCUMENT_STATUS.WAIT_FOR_FORWARDING;
  const { rerender } = render(
    <DocumentStatus
      status={status}
      errorCode="KNOWLEDGE_UPLOAD_DISPATCH_UNAVAILABLE"
    />
  );
  expect(
    screen.getByText("document.status.waitForIngestionService")
  ).toBeVisible();

  rerender(<DocumentStatus status={status} />);
  expect(screen.getByText("document.status.waitForForwarding")).toBeVisible();
});
