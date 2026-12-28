// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
} from "react";
import { App } from "antd";
import { useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";

import type { PdfNavigation } from "@/types/file";
import type {
  AidpChunk,
  AidpChunkDetail,
  AidpStructureNode,
} from "@/ext_components/aidp/shared/types/chunks";
import { useAidpQueryScope } from "@/ext_components/aidp/shared/hooks/useAidpQueryScope";
import service from "@/ext_components/aidp/shared/services/aidpKnowledgeService";
import log from "@/lib/logger";

const hasPages = (chunk: AidpChunk) =>
  !!chunk.page_ids?.length &&
  chunk.page_ids.every((p) => Number.isInteger(p) && p >= 0);

function sectionFor(
  nodes: AidpStructureNode[],
  chunk: AidpChunk,
  page: number
) {
  const ids = chunk.metadata?.node_ids;
  const contains = (start: number | null, end: number | null) =>
    start != null &&
    end != null &&
    start <= chunk.chunk_id &&
    chunk.chunk_id <= end;
  let best: AidpStructureNode | undefined;
  let rank = 0;
  for (const node of nodes) {
    if (
      node.page_index == null ||
      node.page_end_index == null ||
      page - 1 < node.page_index ||
      page - 1 > node.page_end_index
    )
      continue;
    // Direct associations are stronger evidence than overlapping sibling ranges.
    const score =
      Array.isArray(ids) && ids.includes(node.node_id)
        ? 4
        : contains(node.first_chunk_id, node.last_chunk_id)
          ? 3
          : contains(node.subtree_first_chunk_id, node.subtree_last_chunk_id)
            ? 2
            : 1;
    if (
      score > rank ||
      (score === rank && (node.level ?? 0) > (best?.level ?? 0))
    ) {
      best = node;
      rank = score;
    }
  }
  return best?.node_id;
}

interface Options {
  navigation?: PdfNavigation;
  kdsId: string;
  fileUuid: string;
  chunks: AidpChunk[];
  page: number;
  pageSize: number;
  onPage: (page: number) => void;
  paused: boolean;
}

interface Focus {
  id?: number;
  node?: string;
  // Only an explicit navigation scrolls the list. Passive reading must not snap it.
  targetPage?: number;
}

export function useAidpPdfSync({
  navigation,
  kdsId,
  fileUuid,
  chunks,
  page,
  pageSize,
  onPage,
  paused,
}: Options) {
  const scope = useAidpQueryScope();
  const { t } = useTranslation();
  const { message } = App.useApp();
  const list = useRef<HTMLDivElement>(null);
  const request = useRef<AbortController | null>(null);
  const timer = useRef<number | undefined>(undefined);
  const manualPage = useRef(false);
  const readingList = useRef(false);
  const [focus, setFocus] = useState<Focus>({});
  const [missingPages, setMissingPages] = useState(false);
  const structure = useQuery({
    queryKey: [...scope.key, "file-structure", kdsId, fileUuid],
    queryFn: ({ signal }) => service.getFileStructure(kdsId, fileUuid, signal),
    enabled: scope.enabled && !!navigation,
    // Switching back from the summary can reuse the same tree. Chunk writes
    // and the panel refresh action invalidate it explicitly.
    staleTime: 60_000,
    refetchOnWindowFocus: false,
    retry: false,
  });
  const data = structure.data;
  const available =
    !!navigation &&
    !missingPages &&
    data?.page_available === true &&
    data.nodes.every((n) => n.page_index != null && n.page_end_index != null) &&
    chunks.every(hasPages);
  const enabled = available && !paused;
  const cancel = useCallback(() => {
    window.clearTimeout(timer.current);
    request.current?.abort();
    request.current = null;
  }, []);

  const locate = useCallback(
    async (pdfPage: number, node?: AidpStructureNode) => {
      if (!navigation || !data) return;
      cancel();
      const controller = new AbortController();
      request.current = controller;
      const { signal } = controller;
      try {
        const id = node?.subtree_first_chunk_id;
        let hit: AidpChunkDetail | null = null;
        if (!node)
          hit = await service.locateChunk(kdsId, fileUuid, pdfPage, signal);
        else if (id != null) hit = await service.getChunk(kdsId, id, signal);
        if (signal.aborted) return;
        if (!hit) {
          setFocus({ node: node?.node_id });
          return;
        }
        if (!hasPages(hit)) {
          setMissingPages(true);
          return;
        }
        const offset = hit.offset;
        if (offset == null || !Number.isSafeInteger(offset) || offset < 0)
          throw new Error("Missing file offset");
        const targetPage = Math.floor(offset / pageSize) + 1;
        setFocus({
          id: hit.chunk_id,
          node: node?.node_id ?? sectionFor(data.nodes, hit, pdfPage),
          targetPage,
        });
        onPage(targetPage);
      } catch (error) {
        if (signal.aborted) return;
        log.error("Failed to locate AIDP PDF chunk", error);
        setFocus({});
        message.warning(t("aidpKnowledge.positionFailed"));
      }
    },
    [navigation, data, cancel, kdsId, fileUuid, pageSize, onPage, message, t]
  );

  useEffect(() => {
    if (!navigation || !enabled) return;
    const read = (pdfPage: number) => {
      cancel();
      readingList.current = false;
      manualPage.current = false;
      timer.current = window.setTimeout(() => void locate(pdfPage), 150);
    };
    const unsubscribe = navigation.subscribe(read);
    // The PDF may already be on a later page when the summary is dismissed.
    if (navigation.page && !manualPage.current) read(navigation.page);
    return () => {
      unsubscribe();
      cancel();
    };
  }, [navigation, enabled, cancel, locate]);

  const readChunk = useCallback(
    (chunk: AidpChunk) => {
      if (!navigation || !enabled || !data) return;
      cancel();
      const pdfPage = chunk.page_ids.includes(navigation.page - 1)
        ? navigation.page
        : chunk.page_ids[0] + 1;
      setFocus({
        id: chunk.chunk_id,
        node: sectionFor(data.nodes, chunk, pdfPage),
      });
      if (navigation.page !== pdfPage) navigation.jump(pdfPage);
    },
    [navigation, enabled, data, cancel]
  );

  useLayoutEffect(() => {
    const container = list.current;
    if (!enabled || !container || !chunks.length) return;
    if (manualPage.current) {
      manualPage.current = false;
      container.scrollTop = 0;
      readChunk(chunks[0]);
      return;
    }
    if (focus.targetPage !== page || focus.id == null) return;
    const card = container.querySelector<HTMLElement>(
      `[data-chunk-id="${focus.id}"]`
    );
    if (!card) return;
    readingList.current = false;
    const top =
      container.scrollTop +
      card.getBoundingClientRect().top -
      container.getBoundingClientRect().top -
      4;
    const smooth = !window.matchMedia("(prefers-reduced-motion: reduce)")
      .matches;
    container.scrollTo({ top, behavior: smooth ? "smooth" : "instant" });
  }, [enabled, chunks, focus, page, readChunk]);

  useEffect(() => {
    const container = list.current;
    if (!enabled || !container) return;
    let frame = 0;
    const takeControl = () => {
      if (!readingList.current) {
        container.scrollTo({ top: container.scrollTop, behavior: "instant" });
        readingList.current = true;
      }
      cancel();
    };
    const scroll = () => {
      if (!readingList.current || frame) return;
      frame = requestAnimationFrame(() => {
        frame = 0;
        if (!readingList.current || !chunks.length) return;
        const line =
          container.getBoundingClientRect().top + container.clientHeight * 0.22;
        const bottom =
          container.scrollTop + container.clientHeight >=
          container.scrollHeight - 1;
        const cards =
          container.querySelectorAll<HTMLElement>("[data-chunk-id]");
        const index = bottom
          ? chunks.length - 1
          : Array.from(cards).findIndex(
              (card) => card.getBoundingClientRect().bottom > line
            );
        const chunk = chunks[container.scrollTop < 1 ? 0 : index];
        if (chunk && chunk.chunk_id !== focus.id) readChunk(chunk);
      });
    };
    const actions = ["wheel", "pointerdown", "touchstart", "keydown"];
    actions.forEach((type) =>
      container.addEventListener(type, takeControl, { passive: true })
    );
    container.addEventListener("scroll", scroll, { passive: true });
    return () => {
      actions.forEach((type) =>
        container.removeEventListener(type, takeControl)
      );
      container.removeEventListener("scroll", scroll);
      cancelAnimationFrame(frame);
    };
  }, [enabled, chunks, focus.id, readChunk, cancel]);

  const select = (heading: AidpStructureNode) => {
    if (!enabled || !data || heading.page_index == null) return;
    const pdfPage = heading.page_index + 1;
    // A grouping heading can share its anchor with the first subtitle.
    // Follow only its own descendants, never a sibling with an overlapping range.
    let node = heading;
    for (const child of data.nodes) {
      if (node.first_chunk_id != null || node.subtree_first_chunk_id == null)
        break;
      if (
        child.parent_id === node.node_id &&
        child.page_index === heading.page_index &&
        child.subtree_first_chunk_id === heading.subtree_first_chunk_id
      )
        node = child;
    }
    readingList.current = false;
    manualPage.current = false;
    setFocus({ node: node.node_id });
    navigation.jump(pdfPage);
    void locate(pdfPage, node);
  };
  const beforePageChange = () => {
    if (!enabled) return;
    cancel();
    manualPage.current = true;
    readingList.current = false;
    setFocus({});
  };
  return {
    list,
    select,
    beforePageChange,
    nodes: available ? data.nodes : [],
    focus: enabled ? focus : {},
    disabled: !enabled,
    structureError: !!navigation && structure.isError,
    retry: structure.refetch,
  };
}
