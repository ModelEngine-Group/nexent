// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { act, renderHook } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import {
  KnowledgeBaseProvider,
  useKnowledgeBaseContext,
} from "../../app/[locale]/knowledges/contexts/KnowledgeBaseContext";
import knowledgeBaseService from "@/services/knowledgeBaseService";
import type { KnowledgeBase, KnowledgeBaseStatistics } from "@/types/knowledgeBase";

const configuration = vi.hoisted(() => ({
  datamateUrl: null as string | null,
}));
const translate = (key: string) => key;
function catalogRow(id: number): KnowledgeBase {
  return {
    id: String(id), knowledge_id: id, name: `Knowledge base ${id}`,
    description: null, chunkCount: 0, documentCount: 0, createdAt: null,
    embeddingModel: "embed", is_multimodal: true, avatar: "", chunkNum: 0, language: "",
    nickname: "", parserId: "", permission: "EDIT", tokenNum: 0,
    source: "nexent", statisticsState: "pending",
  };
}

function pendingStatistics() {
  let resolve!: (value: Map<number, KnowledgeBaseStatistics>) => void;
  const promise = new Promise<Map<number, KnowledgeBaseStatistics>>((done) => { resolve = done; });
  return { promise, resolve };
}
vi.mock("react-i18next", () => ({ useTranslation: () => ({ t: translate }) }));
vi.mock("@/hooks/useConfig", () => ({
  useConfig: () => ({ appConfig: configuration }),
}));
vi.mock("@/services/knowledgeBaseService", () => ({
  default: { getKnowledgeBasesInfo: vi.fn(), deleteKnowledgeBase: vi.fn(), getPageStatistics: vi.fn() },
}));

describe("local catalog server pagination", () => {
  it("keeps a failed deletion separate from list loading errors", async () => {
    const failure = new Error("indexing");
    vi.mocked(knowledgeBaseService.deleteKnowledgeBase).mockRejectedValueOnce(
      failure
    );
    const { result } = renderHook(useKnowledgeBaseContext, {
      wrapper: KnowledgeBaseProvider,
    });
    await act(async () => {
      await expect(result.current.deleteKnowledgeBase("kb")).rejects.toBe(
        failure
      );
    });
    expect(result.current.state.error).toBeNull();
  });

  beforeEach(() => {
    configuration.datamateUrl = null;
    vi.mocked(knowledgeBaseService.getKnowledgeBasesInfo)
      .mockReset()
      .mockResolvedValue({ knowledgeBases: [], total: 30, hasMore: false });
    vi.mocked(knowledgeBaseService.getPageStatistics).mockReset();
  });

  it("publishes the page while statistics are pending and merges one batch by ID", async () => {
    const pending = pendingStatistics();
    vi.mocked(knowledgeBaseService.getKnowledgeBasesInfo).mockResolvedValue({
      knowledgeBases: [catalogRow(1), catalogRow(2)], total: 2,
    });
    vi.mocked(knowledgeBaseService.getPageStatistics).mockReturnValue(pending.promise);
    const { result } = renderHook(useKnowledgeBaseContext, { wrapper: KnowledgeBaseProvider });
    await act(() => result.current.fetchKnowledgeBases(true, false, false));
    expect(result.current.state.isLoading).toBe(false);
    expect(result.current.state.knowledgeBases[0]).toMatchObject({
      statisticsState: "pending", embeddingModel: "embed", is_multimodal: true,
    });
    expect(knowledgeBaseService.getPageStatistics).toHaveBeenCalledExactlyOnceWith([1, 2], expect.any(AbortSignal));

    await act(async () => pending.resolve(new Map([
      [2, { documentCount: 3, chunkCount: 8, statisticsState: undefined }],
      [1, { statisticsState: "unavailable" }],
    ])));
    expect(result.current.state.knowledgeBases[0]).toMatchObject({
      statisticsState: "unavailable", embeddingModel: "embed", is_multimodal: true,
    });
    expect(result.current.state.knowledgeBases[1]).toMatchObject({ name: "Knowledge base 2", documentCount: 3, chunkCount: 8 });
    expect(result.current.state.error).toBeNull();
  });

  it("cancels obsolete statistics when a new catalog page replaces them", async () => {
    const first = pendingStatistics();
    const second = pendingStatistics();
    vi.mocked(knowledgeBaseService.getKnowledgeBasesInfo)
      .mockResolvedValueOnce({ knowledgeBases: [catalogRow(1)] })
      .mockResolvedValueOnce({ knowledgeBases: [catalogRow(1)] });
    vi.mocked(knowledgeBaseService.getPageStatistics)
      .mockReturnValueOnce(first.promise)
      .mockReturnValueOnce(second.promise);
    const { result } = renderHook(useKnowledgeBaseContext, { wrapper: KnowledgeBaseProvider });
    await act(() => result.current.fetchKnowledgeBases(true, false, false));
    const oldSignal = vi.mocked(knowledgeBaseService.getPageStatistics).mock.calls[0][1];
    await act(() => result.current.fetchKnowledgeBases(true, false, false, { keyword: "new" }));
    expect(oldSignal?.aborted).toBe(true);
    await act(async () => {
      second.resolve(new Map([[1, { documentCount: 4, statisticsState: undefined }]]));
      first.resolve(new Map([[1, { documentCount: 99 }]]));
    });
    expect(result.current.state.knowledgeBases[0].documentCount).toBe(4);
  });

  it("retains offset, limit and filters through explicit refreshes", async () => {
    const { result } = renderHook(useKnowledgeBaseContext, {
      wrapper: KnowledgeBaseProvider,
    });
    await act(async () => {
      await result.current.fetchKnowledgeBases(true, false, false, {
        offset: 24,
        limit: 12,
        keyword: "test",
        sources: ["nexent"],
      });
    });
    expect(knowledgeBaseService.getKnowledgeBasesInfo).toHaveBeenLastCalledWith(
      true,
      false,
      null,
      null,
      expect.objectContaining({ offset: 24, limit: 12, keyword: "test" }),
      { strict: true, deferStatistics: true }
    );
    await act(async () => {
      await result.current.refreshKnowledgeBaseData();
    });
    expect(knowledgeBaseService.getKnowledgeBasesInfo).toHaveBeenLastCalledWith(
      false,
      true,
      null,
      null,
      expect.objectContaining({ offset: 24, limit: 12, sources: ["nexent"] }),
      { strict: true, deferStatistics: true }
    );
    await act(async () => {
      await result.current.refreshKnowledgeBaseDataWithDataMate();
    });
    expect(knowledgeBaseService.getKnowledgeBasesInfo).toHaveBeenLastCalledWith(
      false,
      true,
      null,
      null,
      expect.objectContaining({ offset: 24, limit: 12 }),
      { strict: true, deferStatistics: true }
    );
  });

  it("resets offset when the caller starts a new filter and exposes failures", async () => {
    const { result } = renderHook(useKnowledgeBaseContext, {
      wrapper: KnowledgeBaseProvider,
    });
    await act(async () => {
      await result.current.fetchKnowledgeBases(true, false, false, {
        offset: 12,
        limit: 12,
      });
    });
    await act(async () => {
      await result.current.fetchKnowledgeBases(true, false, false, {
        offset: 0,
        limit: 20,
        keyword: "new",
      });
    });
    expect(knowledgeBaseService.getKnowledgeBasesInfo).toHaveBeenLastCalledWith(
      true,
      false,
      null,
      null,
      { offset: 0, limit: 20, keyword: "new" },
      { strict: true, deferStatistics: true }
    );
    vi.mocked(knowledgeBaseService.getKnowledgeBasesInfo).mockRejectedValueOnce(
      new Error("offline")
    );
    await act(async () => {
      await result.current.fetchKnowledgeBases(true, false, false);
    });
    expect(result.current.state.error).toBe(
      "knowledgeBase.error.fetchListRetry"
    );
    expect(result.current.state.isLoading).toBe(false);
  });
  it("reads the canonical page after DataMate synchronization instead of appending all synced records", async () => {
    configuration.datamateUrl = "http://datamate.test";
    vi.mocked(knowledgeBaseService.getKnowledgeBasesInfo)
      .mockResolvedValueOnce({
        knowledgeBases: [],
        total: 25,
        dataMateSyncError: undefined,
      })
      .mockResolvedValueOnce({
        knowledgeBases: [],
        total: 25,
        hasMore: true,
        nextOffset: 24,
      });
    const { result } = renderHook(useKnowledgeBaseContext, {
      wrapper: KnowledgeBaseProvider,
    });
    await act(async () => {
      await result.current.fetchKnowledgeBases(true, false, true, {
        offset: 12,
        limit: 12,
      });
    });
    expect(knowledgeBaseService.getKnowledgeBasesInfo).toHaveBeenNthCalledWith(
      2,
      true,
      false,
      null,
      "http://datamate.test",
      { offset: 12, limit: 12 },
      { strict: true, deferStatistics: true }
    );
    expect(result.current.listPagination.total).toBe(25);
    expect(result.current.listPagination.nextOffset).toBe(24);
  });

  it("ignores an older page response after a newer page has completed", async () => {
    let resolveFirst!: (value: {
      knowledgeBases: never[];
      total: number;
    }) => void;
    const firstResult = new Promise<{ knowledgeBases: never[]; total: number }>(
      (resolve) => {
        resolveFirst = resolve;
      }
    );
    vi.mocked(knowledgeBaseService.getKnowledgeBasesInfo)
      .mockReturnValueOnce(firstResult)
      .mockResolvedValueOnce({ knowledgeBases: [], total: 20 });
    const { result } = renderHook(useKnowledgeBaseContext, {
      wrapper: KnowledgeBaseProvider,
    });
    let pending!: Promise<void>;
    act(() => {
      pending = result.current.fetchKnowledgeBases(true, false, false, {
        offset: 12,
        limit: 12,
      });
    });
    await act(async () => {
      await result.current.fetchKnowledgeBases(true, false, false, {
        offset: 0,
        limit: 20,
      });
    });
    await act(async () => {
      resolveFirst({ knowledgeBases: [], total: 99 });
      await pending;
    });
    expect(result.current.listPagination.total).toBe(20);
    expect(result.current.state.isLoading).toBe(false);
  });
});
