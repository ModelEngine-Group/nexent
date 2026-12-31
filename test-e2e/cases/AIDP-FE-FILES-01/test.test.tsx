// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import React from "react";
import {
  act,
  fireEvent,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { describe, expect, it, onTestFinished, vi } from "vitest";
import { useGlobalConfigStore } from "@/stores/global";
import {
  advance,
  base,
  file,
  filesResponse,
  identity,
  folderTreeResponse,
  kb,
  matching,
  mount,
  reply,
  requests,
  server,
  settle,
  t,
  UploadTransport,
} from "../../infra/automation/d1/frontend/aidp-fixtures";
import AidpKnowledgeTasksTab from "@/ext_components/aidp/pages/knowledge-files/AidpKnowledgeTasksTab";
import FileDetail from "@/ext_components/aidp/pages/knowledge-file-detail/AidpFileDetailView";
import AidpKnowledgeFilesPage from "@/ext_components/aidp/pages/knowledge-files/AidpKnowledgeFilesPage";

const path = base + "/kb-a/folders/tree";
const detailPath = base + "/kb-a";
const removePath = base + "/kb-a/documents/remove";
const movePath = base + "/kb-a/files/move";
const downloadPath = detailPath + "/documents/download";
const onOpenFile = vi.fn();
const page = () => (
  <AidpKnowledgeFilesPage
    knowledgeBase={kb}
    onOpenFile={onOpenFile}
    onBack={() => {}}
    onDelete={() => {}}
    onUpdated={() => {}}
  />
);
const disablePreview = () => {
  const { config, setConfig } = useGlobalConfigStore.getState();
  setConfig({ ...config, DISABLE_FILE_PREVIEW: "true" });
  onTestFinished(() => setConfig(config));
};
const checkFileNameOpensDetails = () => {
  fireEvent.click(screen.getByText(file.file_name));
  expect(onOpenFile).toHaveBeenCalledWith(
    expect.objectContaining({ file_uuid: file.file_uuid }),
    "/",
  );
  expect(matching(downloadPath, "POST")).toHaveLength(0);
};
const headerCount = () =>
  screen
    .getAllByText(t("aidpKnowledge.detailTabFiles"))
    .find((element) => element.tagName === "DT")!.parentElement!;
const deleteDialogButton = () =>
  within(screen.getByRole("dialog")).getByRole("button", {
    name: /删\s*除/,
  });
const confirmDelete = () => fireEvent.click(deleteDialogButton());
// The page also renders the KB-level delete and the batch delete; scope the
// query to the file's own row so only its action button is clicked.
const rowDelete = () =>
  within(screen.getByText(file.file_name).closest("tr")!).getByRole("button", {
    name: t("common.delete"),
  });

describe("AIDP-FE-FILES-01", () => {
  it("tracks graph progress and failure from History in release mode", async () => {
    vi.useFakeTimers();
    identity.aidpPocMode = false;
    const history = detailPath + "/upload-tasks";
    let phase = 0;
    let visible = true;
    server.handler = (request) => {
      if (request.url.pathname !== history)
        throw new Error("Unexpected detail request");
      const completed = ["ocr", "chunker", "embedding", "vdb"].map(
        (stage_name) => ({
          stage_name,
          stage_progress_percent: 100,
          stage_status: "COMPLETED",
        }),
      );
      const failed = phase === 5;
      const graph = {
        stage_name: "graph",
        stage_status: failed ? "FAILED" : "RUNNING",
        progress_current: phase === 4 ? 270 : 216,
        progress_total: 270,
      };
      const stages = [
        null,
        [{ ...completed[0], stage_status: "RUNNING" }, completed[1]],
        completed,
        [...completed, graph],
        [...completed, graph],
        [...completed, graph],
      ][phase];
      return reply({
        value: visible
          ? [
              {
                file_name: "graph.pdf",
                file_uuid: "file-a",
                file_size: "763337",
                status: failed ? "GRAPHFAILED" : "EXTRACTING",
                finished_at: 1797317698,
                extraction_failure_reason: failed
                  ? '{"error_code":60001,"msg":"Extraction failed"}'
                  : undefined,
                created_at: "2026-12-16T01:56:51Z",
                stages,
                stage_progresses: phase === 3 ? '{"graph":80.0}' : "{}",
                stage_durations: failed ? '{"graph":19817.86}' : "{}",
                total_duration: failed ? 19835 : null,
              },
            ]
          : [],
        stats: {
          total: 345,
          extracting: failed ? 0 : 266,
          failed: failed ? 67 : 0,
          success: 12,
          queued: 0,
        },
        total_count: 345,
        total_reliable: true,
        has_more: true,
      });
    };
    mount(
      <AidpKnowledgeTasksTab
        knowledgeBaseId="kb-a"
        graphEnabled
        canEdit={false}
        pollingPaused={false}
      />,
    );
    await advance(5);
    const row = within(screen.getByText("graph.pdf").closest("tr")!);
    expect(row.getByText("0%")).toBeInTheDocument();
    fireEvent.click(
      row.getByRole("button", { name: t("aidpKnowledge.taskDetails") }),
    );
    await advance(5);
    const details = within(screen.getByRole("dialog"));
    expect(details.getAllByRole("columnheader")).toHaveLength(4);
    expect(details.getAllByRole("progressbar")).toHaveLength(6);
    const totalBar = () =>
      details.getByRole("progressbar", {
        name: t("aidpKnowledge.taskOverall"),
      });
    expect(totalBar()).toHaveAttribute("aria-valuenow", "0");
    expect(details.getByText(/2026-12-16/)).toBeInTheDocument();
    expect(
      details.getByText(t("aidpKnowledge.taskPreparing")),
    ).toBeInTheDocument();
    async function tick(expected: number) {
      phase++;
      await advance(10_000);
      await advance(5);
      expect(totalBar()).toHaveAttribute("aria-valuenow", String(expected));
      const currentRow = within(screen.getByRole("row", { name: /graph.pdf/ }));
      expect(currentRow.getByRole("progressbar")).toHaveAttribute(
        "aria-valuenow",
        String(expected),
      );
    }
    await tick(40);
    expect(
      details.getByText(t("aidpKnowledge.taskFinishing")),
    ).toBeInTheDocument();
    await tick(80);
    expect(
      details.getByText(
        t("aidpKnowledge.taskWaitingFor", {
          stage: t("aidpKnowledge.taskStageGraph"),
        }),
      ),
    ).toBeInTheDocument();
    await tick(96);
    expect(details.getByText(/216 \/ 270/)).toBeInTheDocument();
    await tick(99);
    visible = false;
    await advance(10_000);
    await advance(5);
    expect(screen.getAllByText("graph.pdf")).toHaveLength(1);
    expect(totalBar()).toHaveAttribute("aria-valuenow", "99");
    visible = true;
    await tick(96);
    expect(details.getByText("60001")).toBeInTheDocument();
    expect(details.getByText("Extraction failed")).toBeInTheDocument();
    expect(details.getByText("5h 30m 18s")).toBeInTheDocument();
    expect(details.getAllByRole("progressbar")).toHaveLength(6);
    expect(details.queryByText(t("aidpKnowledge.retryTask"))).toBeNull();
    expect(requests.filter((r) => r.url.pathname !== history)).toHaveLength(0);
    const count = matching(history).length;
    await advance(10_000);
    expect(matching(history)).toHaveLength(count + 1);
  });

  it("keeps non-graph progress, legacy rows and mixed failure retries separate", async () => {
    identity.aidpPocMode = false;
    const history = detailPath + "/upload-tasks";
    const stages = ["chunker", "embedding", "vdb"].map((stage_name) => ({
      stage_name,
      stage_progress_percent: 100,
      stage_status: "COMPLETED",
    }));
    let retryAttempt = 0;
    server.handler = (request) => {
      if (request.url.pathname === history)
        return reply({
          value: [
            {
              file_name: "done.txt",
              file_uuid: "a",
              status: "COMPLETED",
              stages,
            },
            {
              file_name: "legacy.txt",
              file_uuid: "b",
              status: "EXTRACTING",
              stage_progresses: "invalid",
            },
            {
              file_name: "report.v2",
              file_type: "pdf",
              file_uuid: "report",
              status: "EXTRACTING",
              stages,
            },
            { file_name: "failed.txt", file_uuid: "c", status: "FAILED" },
            { file_name: "graph.pdf", file_uuid: "d", status: "GRAPHFAILED" },
          ],
          total_count: 5,
          total_reliable: true,
          stats: { total: 5, success: 1, extracting: 2, queued: 0, failed: 2 },
        });
      if (request.url.pathname === history + "/retry") {
        retryAttempt++;
        if (retryAttempt === 3)
          return reply({
            summary: { total: 1, success: 1, failed: 0 },
            failed_list: [],
          });
        const success = retryAttempt === 1 ? 1 : 0;
        return reply({
          summary: { total: success + 1, success, failed: 1 },
          failed_list: [{ file_uuid: "d", reason: "Graph retry rejected" }],
        });
      }
      throw new Error("Unexpected request");
    };
    mount(
      <AidpKnowledgeTasksTab
        knowledgeBaseId="kb-a"
        canEdit
        pollingPaused={false}
      />,
    );
    await screen.findByText("done.txt");
    const row = (name: string) => within(screen.getByText(name).closest("tr")!);
    expect(row("done.txt").getByText("100%")).toBeInTheDocument();
    expect(row("report.v2").getByText("75%")).toBeInTheDocument();
    expect(row("legacy.txt").getByRole("progressbar")).toHaveAttribute(
      "aria-valuenow",
      "0",
    );
    fireEvent.click(row("done.txt").getByRole("checkbox"));
    fireEvent.click(row("legacy.txt").getByRole("checkbox"));
    expect(screen.getByTestId("task-batch-retry")).toBeDisabled();
    fireEvent.click(row("failed.txt").getByRole("checkbox"));
    fireEvent.click(row("graph.pdf").getByRole("checkbox"));
    fireEvent.click(screen.getByTestId("task-batch-retry"));
    await waitFor(() =>
      expect(
        requests.find((r) => r.url.pathname === history + "/retry")?.body,
      ).toEqual({
        retry_file_info: [
          { file_uuid: "c", only_retry_graph: false },
          { file_uuid: "d", only_retry_graph: true },
        ],
      }),
    );
    for (const [title, success] of [
      ["aidpKnowledge.retryBatchPartial", 1],
      ["aidpKnowledge.retryBatchFailed", 0],
    ] as const) {
      const dialog = await screen.findByRole("dialog");
      expect(dialog).toHaveTextContent(t(title, { success, failed: 1 }));
      expect(dialog).toHaveTextContent("graph.pdf");
      expect(dialog).toHaveTextContent("Graph retry rejected");
      fireEvent.click(within(dialog).getByRole("button"));
      await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
      expect(row("failed.txt").getByRole("checkbox")).not.toBeChecked();
      expect(row("graph.pdf").getByRole("checkbox")).toBeChecked();
      fireEvent.click(screen.getByTestId("task-batch-retry"));
    }
    expect(
      await screen.findByText(
        t("aidpKnowledge.retryBatchSuccess", { success: 1 }),
      ),
    ).toBeInTheDocument();
    expect(row("graph.pdf").getByRole("checkbox")).not.toBeChecked();
    expect(
      requests
        .filter((r) => r.url.pathname === history + "/retry")
        .slice(1)
        .map((r) => r.body),
    ).toEqual(
      Array(2).fill({
        retry_file_info: [{ file_uuid: "d", only_retry_graph: true }],
      }),
    );
  });

  it("uses flat files and uploads without directory fields in release mode", async () => {
    vi.useFakeTimers();
    identity.aidpPocMode = false;
    disablePreview();
    const flatPath = detailPath + "/files";
    const fieldsPath = "/api/aidp-mgmt/ontology/domains/42/metadata-fields";
    let total = 11;
    const original = server.handler;
    const ingested = { ...file, status: undefined, file_status: 0 };
    const removing = {
      ...ingested,
      file_uuid: "22222222-2222-4222-8222-222222222222",
      file_name: "removing.txt",
      file_status: 1,
    };
    server.handler = (request) => {
      if (request.url.pathname === detailPath)
        return reply({ ...kb, bind_lib_id: 42, bind_lib_type: "ontology" });
      if (request.url.pathname === fieldsPath)
        return matching(fieldsPath).length === 1
          ? reply({ detail: "unavailable" }, 503)
          : reply({ value: [], total_count: 0 });
      if (request.url.pathname === flatPath) {
        const params = request.url.searchParams;
        if (params.get("keyword")) {
          const first = params.get("page") === "1";
          return reply({
            ...filesResponse(first ? [ingested] : []),
            total_reliable: false,
            has_more: first,
          });
        }
        if (params.get("page") === "2")
          return reply(filesResponse(total > 10 ? [ingested] : [], total));
        return reply(filesResponse([ingested, removing], total));
      }
      return original(request);
    };
    mount(page());
    await advance(10);
    expect(matching(flatPath)).toHaveLength(1);
    checkFileNameOpensDetails();
    expect(
      screen.queryByText(t("aidpKnowledge.detailTabSensitiveWords")),
    ).toBeNull();
    expect(screen.queryByText(t("aidpKnowledge.fileMoveAction"))).toBeNull();
    expect(rowDelete()).toBeEnabled();
    const row = screen.getByText(removing.file_name).closest("tr")!;
    expect(within(row).getByRole("checkbox")).toBeDisabled();
    expect(
      within(row).getByRole("button", { name: t("aidpKnowledge.download") }),
    ).toBeEnabled();
    expect(
      within(row).getByText(t("aidpKnowledge.fileStatusRemoving")),
    ).toBeInTheDocument();
    const more = { name: t("aidpKnowledge.moreOperations") };
    expect(within(row).queryByRole("button", more)).toBeNull();
    expect(
      within(screen.getByText(ingested.file_name).closest("tr")!).getByRole(
        "button",
        more,
      ),
    ).toBeEnabled();
    const warning = t("aidpKnowledge.fileMetadataLoadFailed");
    expect(screen.getByText(warning)).toBeInTheDocument();
    fireEvent.click(document.querySelector(".ant-pagination-next button")!);
    await advance(10);
    total = 10;
    fireEvent.click(
      screen.getByRole("button", { name: t("aidpKnowledge.refresh") }),
    );
    await advance(20);
    expect(matching(fieldsPath)).toHaveLength(2);
    expect(screen.queryByText(warning)).toBeNull();
    expect(matching(flatPath).at(-1)!.url.searchParams.get("page")).toBe("1");
    expect(screen.getByText(removing.file_name)).toBeInTheDocument();
    fireEvent.change(
      screen.getByPlaceholderText(t("aidpKnowledge.detailFileSearchAll")),
      {
        target: { value: "guide" },
      },
    );
    await advance(310);
    expect(matching(flatPath).at(-1)!.url.searchParams.get("keyword")).toBe(
      "guide",
    );
    expect(screen.queryByText(removing.file_name)).toBeNull();
    fireEvent.click(document.querySelector(".ant-pagination-next button")!);
    await advance(10);
    expect(matching(flatPath).at(-1)!.url.searchParams.get("page")).toBe("2");
    fireEvent.click(document.querySelector(".ant-pagination-prev button")!);
    await advance(10);
    expect(screen.getByText(ingested.file_name)).toBeInTheDocument();
    fireEvent.click(
      screen.getByRole("button", {
        name: new RegExp(t("aidpKnowledge.importFile")),
      }),
    );
    await advance(5);
    expect(document.querySelector("#aidp-target-folder")).toBeNull();
    const fileInput = document.querySelector("input[type=file]")!;
    const createReader = vi.fn();
    const folder = {
      webkitGetAsEntry: () => ({ isDirectory: true, createReader }),
    };
    const looseFile = new File(["x"], "added.txt");
    fireEvent.drop(fileInput, {
      dataTransfer: {
        items: [
          folder,
          {
            webkitGetAsEntry: () => ({
              name: looseFile.name,
              isFile: true,
              file: (done: (file: File) => void) => done(looseFile),
            }),
          },
        ],
      },
    });
    await advance(5);
    expect(createReader).not.toHaveBeenCalled();
    expect(
      screen.getByText(t("aidpKnowledge.foldersSkipped", { count: 1 })),
    ).toBeInTheDocument();
    await advance(5);
    fireEvent.click(
      screen.getByRole("button", { name: t("aidpKnowledge.importAction") }),
    );
    await advance(5);
    expect(Array.from(UploadTransport.sent[0].body.keys())).toEqual(["files"]);
    expect(screen.getByText(t("uploadCenter.fileUploadWarning"))).toBeInTheDocument();
    expect(screen.queryByText(t("uploadCenter.activeWarning"))).toBeNull();
    await act(async () =>
      UploadTransport.sent[0].complete({
        summary: { total: 1, success: 1, failed: 0 },
        success_list: [{ file_name: "added.txt" }],
        failed_list: [],
      }),
    );
    await advance(30010);
    expect(matching(path)).toHaveLength(0);
  });

  it("keeps chunks and download in release mode and loads previews only in POC mode", async () => {
    identity.aidpPocMode = false;
    const original = server.handler;
    const chunks = detailPath + "/chunks";
    const document = detailPath + "/documents/" + file.file_uuid;
    server.handler = (request) => {
      if (request.url.pathname === chunks) return reply(filesResponse([]));
      if (request.url.pathname === downloadPath)
        return Object.assign(new Response(), {
          // jsdom's Blob lacks the text() method used by the original reader.
          blob: async () => ({ text: async () => "POC preview content" }),
        });
      return original(request);
    };
    const { rerender } = mount(
      <FileDetail
        kdsId={kb.kds_id}
        file={file}
        canEdit
        summaryEnabled
        summaryPreview
        onBack={() => {}}
      />,
    );
    await waitFor(() => expect(matching(chunks)).toHaveLength(1));
    expect(
      screen.getByRole("button", { name: t("aidpKnowledge.download") }),
    ).toBeEnabled();
    expect(screen.queryByText(t("aidpKnowledge.chunksTabSummary"))).toBeNull();
    const fullscreen = { name: t("aidpKnowledge.chunkFullscreenPreview") };
    expect(screen.queryByRole("button", fullscreen)).toBeNull();
    expect(matching(document + "/preview")).toHaveLength(0);
    expect(matching(downloadPath, "POST")).toHaveLength(0);
    expect(matching(document + "/summary")).toHaveLength(0);

    identity.aidpPocMode = true;
    const { config, setConfig } = useGlobalConfigStore.getState();
    act(disablePreview);
    rerender(
      <FileDetail kdsId={kb.kds_id} file={file} canEdit onBack={() => {}} />,
    );
    expect(screen.queryByRole("button", fullscreen)).toBeNull();
    expect(matching(downloadPath, "POST")).toHaveLength(0);
    act(() => setConfig(config));
    expect(await screen.findByText("POC preview content")).toBeVisible();
    expect(screen.getByRole("button", fullscreen)).toBeEnabled();
  });

  it("global counts survive search, empty results and pagination", async () => {
    vi.useFakeTimers();
    const original = server.handler;
    server.handler = (request) => {
      if (request.url.pathname === detailPath && request.method === "GET")
        return reply({ ...kb, document_count: 21 });
      if (request.url.pathname === path) {
        const keyword = request.url.searchParams.get("keyword");
        return reply(
          keyword
            ? folderTreeResponse(
                [],
                keyword === "guide" ? [file] : [],
                keyword === "guide" ? 1 : 0,
              )
            : folderTreeResponse([], [file], 21),
        );
      }
      return original(request);
    };
    mount(page());
    await advance(5);
    expect(headerCount()).toHaveTextContent("21");
    expect(
      screen.getByText(
        t("aidpKnowledge.showTotalSelected", { total: 21, selected: 0 }),
        {
          exact: false,
        },
      ),
    ).toBeInTheDocument();
    fireEvent.click(document.querySelector(".ant-pagination-item-2")!);
    await advance(5);
    expect(matching(path).at(-1)!.url.searchParams.get("page")).toBe("2");
    fireEvent.click(
      screen.getByRole("button", {
        name: t("aidpKnowledge.detailFileSearchInFolder"),
      }),
    );
    const search = screen.getByPlaceholderText(
      t("aidpKnowledge.detailFileSearchInFolder"),
    );
    fireEvent.change(search, { target: { value: "guide" } });
    await advance(310);
    const searches = matching(path).filter(
      ({ url }) => url.searchParams.get("keyword") === "guide",
    );
    expect(searches.map(({ url }) => url.searchParams.get("page"))).toEqual([
      "1",
    ]);
    expect(screen.getByText(file.file_name)).toBeInTheDocument();
    expect(headerCount()).toHaveTextContent("21");
    fireEvent.change(search, { target: { value: "missing" } });
    await advance(310);
    expect(matching(path).at(-1)!.url.searchParams.get("page")).toBe("1");
    expect(
      screen.getByText(t("aidpKnowledge.filesSearchEmpty")),
    ).toBeInTheDocument();
    expect(headerCount()).toHaveTextContent("21");
    fireEvent.change(search, { target: { value: "" } });
    await advance(310);
    expect(screen.getByText(file.file_name)).toBeInTheDocument();
    expect(headerCount()).toHaveTextContent("21");
  });

  it.each([
    [
      "business-code",
      {
        code: "130501",
        message: "upstream down",
        details: { upstream_code: 1089 },
      },
      "errorCode.1089",
    ],
    [
      "upstream-message",
      { message: "Count request failed" },
      "Count request failed",
    ],
  ])(
    "query %s failure is visible instead of an empty file list",
    async (_kind, body, expected) => {
      const original = server.handler;
      server.handler = (request) =>
        request.url.pathname === path ? reply(body, 500) : original(request);
      mount(page());
      expect((await screen.findAllByText(t(expected))).length).toBeGreaterThan(
        0,
      );
      expect(
        screen.queryByText(t("aidpKnowledge.filesSearchEmpty")),
      ).toBeNull();
      expect(matching(path).length).toBeGreaterThanOrEqual(1);
    },
  );

  it("polling pauses while importing and refreshes after upload center completion", async () => {
    vi.useFakeTimers();
    let count = 21;
    let added = false;
    const original = server.handler;
    server.handler = (request) => {
      if (request.url.pathname === detailPath && request.method === "GET")
        return reply({ ...kb, document_count: count });
      if (request.url.pathname === path)
        return reply(
          folderTreeResponse(
            [],
            added ? [{ ...file, file_name: "added.txt" }] : [file],
            count,
          ),
        );
      return original(request);
    };
    mount(page());
    await advance(5);
    expect(headerCount()).toHaveTextContent("21");
    count = 22;
    const before = matching(path).length;
    await advance(30000);
    expect(matching(path).length).toBeGreaterThan(before);
    // The KB-level count comes from the detail endpoint, not the folder page.
    expect(headerCount()).toHaveTextContent("21");
    fireEvent.click(
      screen.getByRole("button", {
        name: new RegExp(t("aidpKnowledge.importFile")),
      }),
    );
    await advance(5);
    const opened = matching(path).length;
    await advance(30000);
    expect(matching(path)).toHaveLength(opened);
    fireEvent.change(document.querySelector("input[type=file]")!, {
      target: { files: [new File(["x"], "added.txt")] },
    });
    await advance(5);
    fireEvent.click(
      screen.getByRole("button", {
        name: t("aidpKnowledge.importAction"),
      }),
    );
    await advance(5);
    // The upload contract carries the target folder and one relative path per
    // file, even for a root upload.
    const uploadForm = UploadTransport.sent[0].body;
    expect(uploadForm.getAll("target_folder")).toEqual(["/"]);
    expect(uploadForm.getAll("relative_paths")).toEqual(["added.txt"]);
    added = true;
    count = 23;
    await act(async () =>
      UploadTransport.sent[0].complete({
        summary: { total: 1, success: 1, failed: 0 },
        success_list: [{ file_name: "added.txt" }],
        failed_list: [],
      }),
    );
    await advance(5);
    expect(matching(path).length).toBeGreaterThanOrEqual(opened + 1);
    expect(screen.getAllByText("added.txt").length).toBeGreaterThan(0);
    await waitFor(() => expect(headerCount()).toHaveTextContent("23"));
  });

  it("file deletion success respects cancellation and refreshes the count", async () => {
    let removed = false;
    const original = server.handler;
    server.handler = (request) => {
      if (request.url.pathname === detailPath && request.method === "GET")
        return reply({ ...kb, document_count: removed ? 0 : 1 });
      if (request.url.pathname === removePath) {
        removed = true;
        return reply({
          summary: { total: 1, success: 1, failed: 0 },
          success_list: [{ file_uuid: file.file_uuid }],
          failed_list: [],
        });
      }
      if (request.url.pathname === path)
        return reply(
          folderTreeResponse([], removed ? [] : [file], removed ? 0 : 1),
        );
      return original(request);
    };
    mount(page());
    await screen.findByText(file.file_name);
    fireEvent.click(rowDelete());
    fireEvent.click(await screen.findByRole("button", { name: /取\s*消/ }));
    await settle();
    expect(matching(removePath, "POST")).toHaveLength(0);
    fireEvent.click(rowDelete());
    await screen.findByRole("dialog");
    const before = matching(path).length;
    confirmDelete();
    await screen.findByText(t("aidpKnowledge.filesEmptyRoot"));
    await waitFor(() => expect(headerCount()).toHaveTextContent("0"));
    expect(matching(path).length).toBeGreaterThan(before);
    expect(matching(removePath, "POST")).toHaveLength(1);
    expect(matching(removePath, "POST")[0].body).toEqual({
      file_uuids: [file.file_uuid],
    });
  });
  it.each(["retry", "cancel"])(
    "file deletion failure keeps the dialog for %s without an unhandled rejection",
    async (action) => {
      const original = server.handler;
      let attempts = 0;
      let deleted = false;
      server.handler = (request) => {
        if (request.url.pathname === detailPath && request.method === "GET")
          return reply({ ...kb, document_count: 1 });
        if (request.url.pathname === removePath) {
          if (++attempts > 1) {
            deleted = true;
            return reply({
              summary: { total: 1, success: 1, failed: 0 },
              success_list: [{ file_uuid: file.file_uuid }],
              failed_list: [],
            });
          }
          return reply({
            summary: { total: 1, success: 0, failed: 1 },
            success_list: [],
            failed_list: [
              {
                file_uuid: file.file_uuid,
                reason_zh: "File deletion rejected",
              },
            ],
          });
        }
        if (request.url.pathname === path && deleted)
          return reply(folderTreeResponse([], [], 0));
        return original(request);
      };
      mount(page());
      await screen.findByText(file.file_name);
      fireEvent.click(rowDelete());
      await screen.findByRole("dialog");
      const before = matching(path).length;
      confirmDelete();
      await screen.findByText("File deletion rejected");
      expect(screen.getByRole("dialog")).toBeInTheDocument();
      expect(
        within(screen.getByRole("dialog")).getByText(
          new RegExp(file.file_name),
        ),
      ).toBeInTheDocument();
      expect(matching(path)).toHaveLength(before);
      expect(
        screen.queryByText(t("aidpKnowledge.deleteDocSuccess")),
      ).toBeNull();
      expect(matching(removePath, "POST")[0].body).toEqual({
        file_uuids: [file.file_uuid],
      });
      await waitFor(() => expect(deleteDialogButton()).toBeEnabled());
      if (action === "retry") {
        confirmDelete();
        await screen.findByText(t("aidpKnowledge.filesEmptyRoot"));
        expect(matching(removePath, "POST")).toHaveLength(2);
        expect(matching(path).length).toBeGreaterThan(before);
      } else {
        fireEvent.click(screen.getByRole("button", { name: /取\s*消/ }));
        expect(matching(removePath, "POST")).toHaveLength(1);
        expect(matching(path)).toHaveLength(before);
      }
      await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    },
  );

  it("batch move keeps failed files selected and shows reasons inline", async () => {
    const secondFile = {
      ...file,
      file_uuid: "8e2b9c37-8d83-4e3d-8472-457a74aa4e53",
      file_name: "report.pdf",
      file_type: "pdf",
    };
    let moved = false;
    const original = server.handler;
    server.handler = (request) => {
      if (request.url.pathname === movePath && request.method === "POST") {
        moved = true;
        return reply({
          summary: { total: 2, success: 1, failed: 1 },
          success_list: [{ file_uuid: file.file_uuid }],
          failed_list: [
            {
              file_uuid: secondFile.file_uuid,
              reason_zh: "目标目录无写权限",
            },
          ],
        });
      }
      if (request.url.pathname === path) {
        return reply(
          folderTreeResponse(
            [{ folder_name: "目标目录", has_child_folders: false }],
            moved ? [secondFile] : [file, secondFile],
            moved ? 1 : 2,
          ),
        );
      }
      return original(request);
    };

    mount(page());
    await screen.findByText(file.file_name);
    await screen.findByText(secondFile.file_name);
    fireEvent.click(
      within(screen.getByText(file.file_name).closest("tr")!).getByRole(
        "checkbox",
      ),
    );
    fireEvent.click(
      within(screen.getByText(secondFile.file_name).closest("tr")!).getByRole(
        "checkbox",
      ),
    );
    fireEvent.click(
      screen.getByRole("button", {
        name: t("aidpKnowledge.fileMoveAction"),
      }),
    );
    const dialog = await screen.findByRole("dialog");
    fireEvent.click(within(dialog).getByText("目标目录"));
    fireEvent.click(within(dialog).getByRole("button", { name: /确\s*定/ }));

    await screen.findByText(
      t("aidpKnowledge.fileMoveResultTitle", {
        success: 1,
        failed: 1,
      }),
    );
    expect(screen.getByText(/目标目录无写权限/)).toBeInTheDocument();
    expect(
      screen.getByText(
        t("aidpKnowledge.fileMoveFailureTarget", {
          folder: "/目标目录",
        }),
      ),
    ).toBeInTheDocument();
    expect(screen.queryByText(file.file_name)).toBeNull();
    const remainingRow = screen
      .getAllByText(secondFile.file_name)
      .map((element) => element.closest("tr"))
      .find((row): row is HTMLTableRowElement => Boolean(row))!;
    expect(within(remainingRow).getByRole("checkbox")).toBeChecked();
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(matching(movePath, "POST")[0].body).toEqual({
      file_uuids: [file.file_uuid, secondFile.file_uuid],
      target_folder: "/目标目录",
    });
  });

  it("status 1/2/6/7 gates row and batch actions", async () => {
    disablePreview();
    const extracting = {
      ...file,
      file_uuid: "11111111-1111-4111-8111-111111111111",
      file_name: "extracting.txt",
      status: 2,
    };
    const removing = {
      ...file,
      file_uuid: "22222222-2222-4222-8222-222222222222",
      file_name: "removing.txt",
      status: 6,
    };
    const removeFailed = {
      ...file,
      file_uuid: "33333333-3333-4333-8333-333333333333",
      file_name: "remove-failed.txt",
      status: 7,
    };
    const original = server.handler;
    server.handler = (request) => {
      if (request.url.pathname === path) {
        return reply(
          folderTreeResponse([], [file, extracting, removing, removeFailed], 4),
        );
      }
      return original(request);
    };

    mount(page());
    await screen.findByText(extracting.file_name);
    checkFileNameOpensDetails();
    const rowFor = (name: string) =>
      screen.getByText(name).closest("tr") as HTMLTableRowElement;

    const extractingRow = rowFor(extracting.file_name);
    expect(
      within(extractingRow).queryByRole("button", {
        name: t("common.delete"),
      }),
    ).toBeNull();
    expect(
      within(extractingRow).getByRole("button", {
        name: t("aidpKnowledge.download"),
      }),
    ).toBeEnabled();
    expect(
      within(extractingRow).getByRole("button", {
        name: t("aidpKnowledge.moreOperations"),
      }),
    ).toBeInTheDocument();
    expect(
      within(extractingRow).getByText(extracting.file_name).closest("button"),
    ).toBeDisabled();

    const removingRow = rowFor(removing.file_name);
    expect(within(removingRow).getByRole("checkbox")).toBeDisabled();
    expect(
      within(removingRow).queryByRole("button", {
        name: t("common.delete"),
      }),
    ).toBeNull();
    expect(
      within(removingRow).queryByRole("button", {
        name: t("aidpKnowledge.moreOperations"),
      }),
    ).toBeNull();

    const removeFailedRow = rowFor(removeFailed.file_name);
    expect(
      within(removeFailedRow).getByRole("button", {
        name: t("common.delete"),
      }),
    ).toBeInTheDocument();
    expect(
      within(removeFailedRow).getByRole("button", {
        name: t("aidpKnowledge.download"),
      }),
    ).toBeDisabled();
    expect(
      within(removeFailedRow).queryByRole("button", {
        name: t("aidpKnowledge.moreOperations"),
      }),
    ).toBeNull();
    expect(
      within(removeFailedRow)
        .getByText(removeFailed.file_name)
        .closest("button"),
    ).toBeDisabled();

    fireEvent.click(within(extractingRow).getByRole("checkbox"));
    fireEvent.click(within(removeFailedRow).getByRole("checkbox"));
    fireEvent.click(
      screen.getByRole("button", {
        name: t("aidpKnowledge.fileMoveAction"),
      }),
    );
    expect(
      await screen.findByText(
        t("aidpKnowledge.statusActionBlocked", { count: 1 }),
      ),
    ).toBeInTheDocument();
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("checks folder contents through the tree endpoint before deletion", async () => {
    const folderName = "目标目录";
    let hasContents = true;
    const original = server.handler;
    server.handler = (request) => {
      if (request.url.pathname === path) {
        const folderPath = request.url.searchParams.get("folder_path");
        if (folderPath === `/${folderName}`) {
          return reply(
            folderTreeResponse(
              [],
              hasContents ? [{ ...file, file_name: "inside.txt" }] : [],
              hasContents ? 1 : 0,
            ),
          );
        }
        return reply(
          folderTreeResponse(
            [
              {
                folder_name: folderName,
                folder_id: 123,
                has_child_folders: false,
              },
            ],
            [],
            0,
          ),
        );
      }
      return original(request);
    };

    mount(page());
    const folderRow = await waitFor(() => {
      const row = screen
        .getAllByText(folderName)
        .map((element) => element.closest("tr"))
        .find((candidate): candidate is HTMLTableRowElement =>
          Boolean(candidate),
        );
      if (!row) throw new Error("folder row not rendered yet");
      return row;
    });
    fireEvent.click(
      within(folderRow).getByRole("button", {
        name: t("aidpKnowledge.moreOperations"),
      }),
    );
    fireEvent.click(screen.getByText(t("aidpKnowledge.folderDelete")));
    await screen.findByText(t("aidpKnowledge.folderDeleteNotEmpty"));
    expect(matching(`${base}/kb-a/folders`, "DELETE")).toHaveLength(0);

    hasContents = false;
    fireEvent.click(
      within(folderRow).getByRole("button", {
        name: t("aidpKnowledge.moreOperations"),
      }),
    );
    fireEvent.click(screen.getByText(t("aidpKnowledge.folderDelete")));
    expect(await screen.findByRole("dialog")).toBeInTheDocument();
    expect(matching(`${base}/kb-a/folders`, "DELETE")).toHaveLength(0);
  });
});
