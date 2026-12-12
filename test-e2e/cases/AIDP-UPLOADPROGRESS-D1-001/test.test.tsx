// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import React from "react";
import { describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import {
  advance,
  base,
  deferred,
  mount,
  reply,
  requests,
  server,
  settle,
  t,
} from "../../infra/automation/d1/frontend/aidp-fixtures";
import AidpKnowledgeTasksTab from "@/ext_components/aidp/pages/knowledge-files/AidpKnowledgeTasksTab";
import type { AidpDocumentItem } from "@/ext_components/aidp/shared/types/management";

const CASE_ID = "AIDP-UPLOADPROGRESS-D1-001";
const tasksPath = (kb = "kb-a") => `${base}/${kb}/upload-tasks`;

const uuid = (value: number) =>
  `00000000-0000-4000-8000-${String(value).padStart(12, "0")}`;

const stage = (name: string, percent: number, status = "PENDING") => ({
  stage_name: name,
  progress_current: 0,
  progress_total: 0,
  stage_progress_percent: percent,
  stage_status: status,
  start_time: 0,
  end_time: 0,
});

const task = (overrides: Partial<AidpDocumentItem>): AidpDocumentItem => ({
  file_uuid: uuid(1),
  file_ino_no: "1",
  file_name: "handbook.pdf",
  file_type: "pdf",
  file_size: 1024,
  status: "EXTRACTING",
  created_at: "2026-11-01T10:00:00Z",
  updated_at: "2026-11-01T10:05:00Z",
  ...overrides,
});

const tasksResponse = (items: AidpDocumentItem[]) => ({
  value: items,
  total_count: items.length,
  total_reliable: true,
  has_more: false,
  stats: {
    total: items.length,
    success: items.filter((item) => item.status === "COMPLETED").length,
    extracting: items.filter((item) => item.status === "EXTRACTING").length,
    failed: items.filter((item) => item.status === "FAILED").length,
    queued: 0,
  },
  retention_days: 30,
});

const mountTab = (knowledgeBaseId = "kb-a", canEdit = false) => (
  <AidpKnowledgeTasksTab
    knowledgeBaseId={knowledgeBaseId}
    canEdit={canEdit}
    pollingPaused={false}
  />
);

const rowOf = (name: string) => screen.getAllByText(name)[0].closest("tr")!;

describe(CASE_ID, () => {
  it("estimates each file progress from equally weighted stages", async () => {
    const first = task({
      file_uuid: uuid(1),
      file_name: "同名文件.pdf",
      stages: [
        stage("ocr", 100, "COMPLETED"),
        stage("chunker", 100, "COMPLETED"),
        stage("embedding", 50, "RUNNING"),
        stage("vdb", 0),
        stage("graph", 0),
      ],
    });
    const second = task({
      file_uuid: uuid(2),
      file_ino_no: "2",
      file_name: "同名文件.pdf",
      status: "COMPLETED",
      stages: [
        stage("ocr", 100, "COMPLETED"),
        stage("chunker", 100, "COMPLETED"),
        stage("embedding", 100, "COMPLETED"),
        stage("vdb", 100, "COMPLETED"),
        stage("graph", 100, "COMPLETED"),
      ],
    });
    serverHandler(tasksResponse([first, second]));

    mount(mountTab());
    await screen.findAllByText("同名文件.pdf");

    const rows = screen.getAllByText("同名文件.pdf").map((cell) => cell.closest("tr")!);
    expect(within(rows[0]).getByText("50%")).toBeInTheDocument();
    expect(within(rows[1]).getByText("100%")).toBeInTheDocument();
    expect(within(rows[0]).getByText(t("aidpKnowledge.taskProgressEstimateShort"))).toBeInTheDocument();
  });

  it("keeps completed, failed and unavailable boundaries", async () => {
    const completedWithoutStages = task({
      file_uuid: uuid(3),
      file_name: "completed.pdf",
      status: "COMPLETED",
      stages: [],
    });
    const failed = task({
      file_uuid: uuid(4),
      file_name: "failed.pdf",
      status: "FAILED",
      stages: [
        stage("ocr", 80, "COMPLETED"),
        stage("chunker", 100, "COMPLETED"),
        stage("embedding", 0, "FAILED"),
        stage("vdb", 0),
        stage("graph", 0),
      ],
    });
    const legacy = task({
      file_uuid: uuid(5),
      file_name: "legacy.pdf",
      status: "EXTRACTING",
      stages: undefined,
    });
    const invalid = task({
      file_uuid: uuid(6),
      file_name: "invalid.pdf",
      stages: [stage("ocr", 100), { ...stage("chunker", 0), stage_progress_percent: "bad" }],
    });
    const clamped = task({
      file_uuid: uuid(7),
      file_name: "clamped.pdf",
      stages: [stage("ocr", 150), stage("vdb", -20)],
    });
    serverHandler(
      tasksResponse([completedWithoutStages, failed, legacy, invalid, clamped])
    );

    mount(mountTab());
    await screen.findAllByText("completed.pdf");

    expect(
      within(rowOf("completed.pdf")).getByText("100%")
    ).toBeInTheDocument();
    expect(within(rowOf("failed.pdf")).getByText("36%")).toBeInTheDocument();
    expect(
      within(rowOf("failed.pdf")).getByText(t("aidpKnowledge.taskFailed"))
    ).toBeInTheDocument();
    expect(
      within(rowOf("legacy.pdf")).getByText(
        t("aidpKnowledge.taskProgressUnavailable")
      )
    ).toBeInTheDocument();
    expect(
      within(rowOf("invalid.pdf")).getByText(
        t("aidpKnowledge.taskProgressUnavailable")
      )
    ).toBeInTheDocument();
    expect(within(rowOf("clamped.pdf")).getByText("50%")).toBeInTheDocument();
  });

  it("polls while a row is uploading even without pipeline counters", async () => {
    vi.useFakeTimers();
    const uploading = task({
      file_uuid: uuid(8),
      file_name: "uploading.pdf",
      status: "UPLOADING",
      stages: [stage("ocr", 25, "RUNNING")],
    });
    serverHandler(
      tasksResponse([uploading])
    );
    mount(mountTab());
    await advance(5);

    expect(within(rowOf("uploading.pdf")).getByText(t("aidpKnowledge.taskUploading"))).toBeInTheDocument();
    const before = requestsFor(tasksPath()).length;
    await advance(10_000);
    expect(requestsFor(tasksPath()).length).toBeGreaterThan(before);
  });

  it("batch retries only the selected failed rows", async () => {
    const failed = task({
      file_uuid: uuid(11),
      file_ino_no: "11",
      file_name: "failed.pdf",
      status: "FAILED",
      stages: [stage("ocr", 40, "FAILED")],
    });
    const completed = task({
      file_uuid: uuid(12),
      file_ino_no: "12",
      file_name: "completed.pdf",
      status: "COMPLETED",
      stages: [stage("ocr", 100, "COMPLETED")],
    });
    const retryPath = `${base}/kb-a/upload-tasks/retry`;
    server.handler = (request) => {
      if (request.url.pathname === tasksPath())
        return reply(tasksResponse([failed, completed]));
      if (request.url.pathname === retryPath)
        return reply({
          summary: { total: 1, success: 1, failed: 0 },
          success_list: [{ file_uuid: failed.file_uuid }],
          failed_list: [],
        });
      throw new Error(`Unhandled ${request.url.pathname}`);
    };
    mount(mountTab("kb-a", true));
    await screen.findByText("failed.pdf");

    const batch = screen.getByTestId("task-batch-retry");
    expect(batch).toBeDisabled();
    expect(
      within(rowOf("completed.pdf")).getByRole("checkbox")
    ).toBeDisabled();

    fireEvent.click(within(rowOf("failed.pdf")).getByRole("checkbox"));
    expect(batch).toBeEnabled();
    fireEvent.click(batch);

    await waitFor(() => expect(requestsFor(retryPath)).toHaveLength(1));
    expect(requestsFor(retryPath)[0].body).toEqual({
      retry_file_info: [{ file_uuid: failed.file_uuid, only_retry_graph: false }],
    });
    await waitFor(() =>
      expect(screen.getByTestId("task-batch-retry")).toBeDisabled()
    );
  });

  it("keeps late knowledge-base responses isolated", async () => {
    const late = deferred<Response>();
    const first = task({ file_uuid: uuid(9), file_name: "kb-a.pdf" });
    const second = task({ file_uuid: uuid(10), file_name: "kb-b.pdf" });
    server.handler = (request) => {
      if (request.url.pathname === tasksPath("kb-a")) return late.promise;
      if (request.url.pathname === tasksPath("kb-b"))
        return reply(tasksResponse([second]));
      throw new Error(`Unhandled ${request.url.pathname}`);
    };

    const view = mount(mountTab("kb-a"));
    await settle();
    view.rerender(mountTab("kb-b"));
    await screen.findByText("kb-b.pdf");
    late.resolve(reply(tasksResponse([first])));
    await settle();

    expect(screen.queryByText("kb-a.pdf")).toBeNull();
    expect(screen.getByText("kb-b.pdf")).toBeInTheDocument();
  });
});

function serverHandler(body: ReturnType<typeof tasksResponse>) {
  server.handler = (request) => {
    if (request.url.pathname === tasksPath()) return reply(body);
    throw new Error(`Unhandled ${request.url.pathname}`);
  };
}

const requestsFor = (path: string) =>
  requests.filter((request) => request.url.pathname === path);
