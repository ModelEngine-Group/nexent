// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import { useEffect, useRef, useState } from "react";
import aidpKnowledgeService from "@/ext_components/aidp/shared/services/aidpKnowledgeService";
import type { AidpDocumentItem } from "@/ext_components/aidp/shared/types/management";
/** One KB the file-name search may query. */
export interface FileSearchTarget {
  id: string;
  name: string;
}

interface FileSearchResult {
  name: string;
  knowledgeBases: string[];
}

const SEARCH_PAGE_SIZE = 20;
const SEARCH_CONCURRENCY = 3;
const SEARCH_TIMEOUT_MS = 8000;

function searchableFileName(item: AidpDocumentItem): string {
  return (item.original_file_name || item.file_name).trim();
}

export function useFilenameSearch(
  value: string,
  targets: FileSearchTarget[],
  disabled: boolean
) {
  const [failed, setFailed] = useState(false);
  const [results, setResults] = useState<FileSearchResult[] | null>(null);
  const [searching, setSearching] = useState(false);
  const generationRef = useRef(0);
  const controllersRef = useRef<Set<AbortController>>(new Set());

  const abortSearches = () => {
    generationRef.current += 1;
    controllersRef.current.forEach((controller) => controller.abort());
    controllersRef.current.clear();
    setSearching(false);
    setFailed(false);
    setResults(null);
  };

  useEffect(() => () => abortSearches(), []);

  const runSearch = () => {
    const keyword = value.trim();
    if (!keyword || disabled) return;
    abortSearches();
    const generation = generationRef.current;
    setResults([]);
    if (targets.length === 0) {
      setSearching(false);
      return;
    }
    setSearching(true);

    const aggregated = new Map<string, FileSearchResult>();
    const queue = [...targets];
    let failures = 0;
    const worker = async () => {
      while (queue.length > 0) {
        if (generation !== generationRef.current) return;
        const target = queue.shift();
        if (!target) return;
        const controller = new AbortController();
        controllersRef.current.add(controller);
        const timeout = window.setTimeout(
          () => controller.abort(),
          SEARCH_TIMEOUT_MS
        );
        try {
          const items = await aidpKnowledgeService.listIngestedFiles(
            target.id,
            1,
            SEARCH_PAGE_SIZE,
            keyword,
            controller.signal
          );
          if (
            controller.signal.aborted ||
            generation !== generationRef.current
          ) {
            return;
          }
          items.forEach((item) => {
            const name = searchableFileName(item);
            if (!name) return;
            const existing = aggregated.get(name);
            if (existing) {
              if (!existing.knowledgeBases.includes(target.name)) {
                existing.knowledgeBases.push(target.name);
              }
              return;
            }
            aggregated.set(name, { name, knowledgeBases: [target.name] });
          });
        } catch {
          failures++;
        } finally {
          window.clearTimeout(timeout);
          controllersRef.current.delete(controller);
        }
      }
    };

    const workers = Array.from(
      { length: Math.min(SEARCH_CONCURRENCY, targets.length) },
      () => worker()
    );
    void Promise.all(workers).then(() => {
      if (generation !== generationRef.current) return;
      setSearching(false);
      setFailed(failures === targets.length);
      setResults(
        Array.from(aggregated.values()).sort((left, right) =>
          left.name.localeCompare(right.name)
        )
      );
    });
  };

  return { results, searching, failed, runSearch, abortSearches };
}
