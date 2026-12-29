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
  AidpFileStructure,
  AidpStructureNode,
} from "@/ext_components/aidp/shared/types/chunks";
import { useAidpQueryScope } from "@/ext_components/aidp/shared/hooks/useAidpQueryScope";
import service from "@/ext_components/aidp/shared/services/aidpKnowledgeService";
import log from "@/lib/logger";

import { hasPages, useAidpPdfSync } from "./useAidpPdfSync";

export interface WordChunkPosition {
  page: number;
  pageSize: number;
  id: number;
  node?: string;
}

export interface WordOutline {
  position?: WordChunkPosition;
  remember: (position: WordChunkPosition) => void;
}

// Word can omit level. Use the same hierarchy as the tree when several
// headings match one chunk. Reading order places parents before children.
function withWordDepths(structure: AidpFileStructure): AidpFileStructure {
  const depths = new Map<string, number>();
  const nodes = structure.nodes.map((node) => {
    const parent = node.parent_id ? depths.get(node.parent_id) : undefined;
    const level = (parent ?? 0) + 1;
    depths.set(node.node_id, level);
    return node.level === level ? node : { ...node, level };
  });
  return { ...structure, nodes };
}

function sectionFor(
  nodes: AidpStructureNode[],
  chunk: AidpChunk,
  page?: number,
  current?: string
) {
  const ids = chunk.metadata?.node_ids;
  const contains = (start: number | null, end: number | null) =>
    start != null &&
    end != null &&
    start <= chunk.chunk_id &&
    chunk.chunk_id <= end;
  let best: AidpStructureNode | undefined;
  let rank = 0;
  let ambiguous = false;
  for (const node of nodes) {
    if (
      page != null &&
      (node.page_index == null ||
        node.page_end_index == null ||
        page - 1 < node.page_index ||
        page - 1 > node.page_end_index)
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
            : page != null
              ? 1
              : 0;
    if (!score) continue;
    if (
      score > rank ||
      (score === rank && (node.level ?? 0) > (best?.level ?? 0))
    ) {
      best = node;
      rank = score;
      ambiguous = false;
    } else if (page == null && score === rank && node.level === best?.level) {
      // Word has no page hint to disambiguate overlapping sibling ranges.
      if (node.node_id === current) best = node;
      ambiguous = true;
    }
  }
  return ambiguous && best?.node_id !== current ? undefined : best?.node_id;
}

interface Options {
  navigation?: PdfNavigation;
  word?: WordOutline;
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

export function useAidpChunkOutlineSync({
  navigation,
  word,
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
  const manualPage = useRef(!!word && !word.position);
  const readingList = useRef(false);
  const [focus, setFocus] = useState<Focus>(() => {
    const saved = word?.position;
    return saved
      ? { id: saved.id, node: saved.node, targetPage: saved.page }
      : {};
  });
  const [missingPages, setMissingPages] = useState(false);
  const structure = useQuery({
    queryKey: [...scope.key, "file-structure", kdsId, fileUuid],
    queryFn: ({ signal }) => service.getFileStructure(kdsId, fileUuid, signal),
    enabled: scope.enabled && (!!navigation || !!word),
    select: word ? withWordDepths : undefined,
    // Switching back from the summary can reuse the same tree. Chunk writes
    // and the panel refresh action invalidate it explicitly.
    staleTime: 60_000,
    refetchOnWindowFocus: false,
    retry: false,
  });
  const data = structure.data;
  const isWord = !!word;
  const available = isWord
    ? !!data?.nodes.length
    : !!navigation &&
      !missingPages &&
      data?.page_available === true &&
      data.nodes.every(
        (n) => n.page_index != null && n.page_end_index != null
      ) &&
      chunks.every(hasPages);
  const enabled = available && !paused;
  const cancel = useCallback(() => {
    window.clearTimeout(timer.current);
    request.current?.abort();
    request.current = null;
  }, []);

  const locate = useCallback(
    async (target: number | AidpStructureNode) => {
      if (!data) return;
      cancel();
      const controller = new AbortController();
      request.current = controller;
      const { signal } = controller;
      try {
        let hit: AidpChunkDetail | null;
        if (typeof target === "number") {
          hit = await service.locateChunk(kdsId, fileUuid, target, signal);
        } else {
          const id = target.subtree_first_chunk_id ?? target.first_chunk_id;
          if (id == null) return;
          hit = await service.getChunk(kdsId, id, signal);
        }
        if (signal.aborted) return;
        if (!hit) {
          setFocus({});
          return;
        }
        if (navigation && !hasPages(hit)) {
          setMissingPages(true);
          return;
        }
        const offset = hit.offset;
        if (offset == null || !Number.isSafeInteger(offset) || offset < 0)
          throw new Error("Missing file offset");
        const targetPage = Math.floor(offset / pageSize) + 1;
        setFocus({
          id: hit.chunk_id,
          node:
            typeof target === "number"
              ? sectionFor(data.nodes, hit, target)
              : target.node_id,
          targetPage,
        });
        onPage(targetPage);
      } catch (error) {
        if (signal.aborted) return;
        log.error("Failed to locate AIDP chunk", error);
        if (navigation) setFocus({});
        message.warning(t("aidpKnowledge.positionFailed"));
      } finally {
        if (request.current === controller) request.current = null;
      }
    },
    [navigation, data, cancel, kdsId, fileUuid, pageSize, onPage, message, t]
  );

  const readPage = useCallback(
    (pdfPage: number) => {
      cancel();
      readingList.current = false;
      manualPage.current = false;
      timer.current = window.setTimeout(() => void locate(pdfPage), 150);
    },
    [cancel, locate]
  );
  useAidpPdfSync(enabled ? navigation : undefined, readPage, manualPage);
  useEffect(() => {
    if (enabled) return cancel;
  }, [enabled, cancel, locate]);

  const remember = word?.remember;
  useEffect(() => {
    if (
      !remember ||
      !enabled ||
      focus.id == null ||
      !chunks.some((chunk) => chunk.chunk_id === focus.id)
    )
      return;
    remember({ page, pageSize, id: focus.id, node: focus.node });
  }, [remember, enabled, chunks, page, pageSize, focus]);

  const readChunk = useCallback(
    (chunk: AidpChunk) => {
      if (!enabled || !data) return;
      cancel();
      if (!navigation) {
        setFocus((previous) => ({
          id: chunk.chunk_id,
          node: sectionFor(data.nodes, chunk, undefined, previous.node),
        }));
        return;
      }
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
    const stalePosition =
      isWord &&
      focus.id != null &&
      !chunks.some((chunk) => chunk.chunk_id === focus.id);
    if (manualPage.current || stalePosition) {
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
  }, [enabled, chunks, focus, page, readChunk, isWord]);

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
    if (!enabled || !data) return;
    if (navigation && heading.page_index == null) return;
    if (
      word &&
      heading.subtree_first_chunk_id == null &&
      heading.first_chunk_id == null
    ) {
      cancel();
      message.info(t("aidpKnowledge.noSectionChunks"));
      return;
    }
    // A grouping heading can share its anchor with the first subtitle.
    // Follow only its own descendants, never a sibling with an overlapping range.
    let node = heading;
    for (const child of data.nodes) {
      if (node.first_chunk_id != null || node.subtree_first_chunk_id == null)
        break;
      if (
        child.parent_id === node.node_id &&
        (!navigation || child.page_index === heading.page_index) &&
        child.subtree_first_chunk_id === heading.subtree_first_chunk_id
      )
        node = child;
    }
    readingList.current = false;
    manualPage.current = false;
    if (navigation && heading.page_index != null) {
      setFocus({ node: node.node_id });
      navigation.jump(heading.page_index + 1);
    }
    void locate(node);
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
    nodes: available && data ? data.nodes : [],
    focus: enabled ? focus : {},
    disabled: !enabled,
    structureError: (!!navigation || !!word) && structure.isError,
    retry: structure.refetch,
  };
}
