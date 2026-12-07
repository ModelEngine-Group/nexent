// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Empty, Spin, message } from "antd";
import { useTranslation } from "react-i18next";

import {
  ResourceDrawer,
  ResourcePagination,
} from "@/components/resource-picker/ResourceDrawer";
import {
  ResourceCollection,
  ResourceItem,
} from "@/components/resource-picker/ResourceItem";
import styles from "@/components/resource-picker/ResourcePickerDrawer.module.css";
import { cn } from "@/lib/utils";
import log from "@/lib/logger";
import knowledgeBaseService from "@/services/knowledgeBaseService";
import type { AidpKnowledgeBaseItem } from "@/types/agentConfig";

interface AidpKnowledgeSelectorModalProps {
  readonly isOpen: boolean;
  readonly onClose: () => void;
  readonly onConfirm: (selected: {
    datasetIds: string[];
    displayNames: string[];
  }) => void;
  readonly selectedDatasetIds: string[];
  readonly title?: string;
  readonly maxSelect?: number;
  /**
   * Optional page provider to override the default managed-AIDP fetch.
   * Used by tools backed by a different endpoint (e.g. the independent
   * AIDP search tool) while keeping the same selection UX.
   */
  readonly itemsProvider?: (
    page: number,
    pageSize: number
  ) => Promise<{ value: AidpKnowledgeBaseItem[]; total_count?: number }>;
  /**
   * Optional hook fired when the user clicks Sync. Defaults to reloading the
   * current page through itemsProvider / the managed fetch.
   */
  readonly onSync?: () => void | Promise<void>;
}

const DEFAULT_PAGE_SIZE = 10;

export default function AidpKnowledgeSelectorModal({
  isOpen,
  onClose,
  onConfirm,
  selectedDatasetIds,
  title,
  maxSelect = 10,
  itemsProvider,
  onSync,
}: AidpKnowledgeSelectorModalProps) {
  const { t } = useTranslation("common");

  const [currentPage, setCurrentPage] = useState(1);
  const [pageItems, setPageItems] = useState<AidpKnowledgeBaseItem[]>([]);
  const [totalCount, setTotalCount] = useState(0);
  const [keyword, setKeyword] = useState("");
  const [loading, setLoading] = useState(false);
  const [tempSelectedIds, setTempSelectedIds] = useState<string[]>([]);

  const nameMap = useRef<Map<string, string>>(new Map());
  // Track if modal is being intentionally closed to prevent prop-change resets
  const isClosingRef = useRef(false);
  // Track initial selected IDs to avoid resetting on prop change after confirm
  const initialSelectedIdsRef = useRef<string[]>([]);

  // ------------------------------------------------------------------
  // Reset all state when modal opens (not when props change)
  // ------------------------------------------------------------------
  useEffect(() => {
    if (!isOpen) {
      isClosingRef.current = false;
      return;
    }
    setCurrentPage(1);
    setPageItems([]);
    setTotalCount(0);
    setKeyword("");
    setTempSelectedIds(selectedDatasetIds);
    initialSelectedIdsRef.current = selectedDatasetIds;
    nameMap.current = new Map();
    isClosingRef.current = false;
  }, [isOpen]);

  // ------------------------------------------------------------------
  // Keep display names in sync with the parent's selectedDatasetIds
  // Only sync when modal is open and not closing (to avoid resetting after confirm)
  // ------------------------------------------------------------------
  useEffect(() => {
    if (!isOpen || isClosingRef.current) return;
    const ids = new Set(selectedDatasetIds.map(String));
    for (const id of nameMap.current.keys()) {
      if (!ids.has(id)) {
        nameMap.current.delete(id);
      }
    }
    // Apply removals made by the parent's permission filter while preserving
    // any selections the user has made in this open modal.
    const previousParentIds = new Set(
      initialSelectedIdsRef.current.map(String)
    );
    const nextParentIds = new Set(selectedDatasetIds.map(String));
    setTempSelectedIds((currentIds) => {
      return currentIds.filter(
        (id) =>
          !previousParentIds.has(String(id)) || nextParentIds.has(String(id))
      );
    });
    initialSelectedIdsRef.current = selectedDatasetIds;
  }, [isOpen, selectedDatasetIds]);

  // ------------------------------------------------------------------
  // Fetch a single page (page 1 on open; arbitrary page via antd Pagination)
  // ------------------------------------------------------------------
  const loadPage = useCallback(
    async (pageNum: number) => {
      setLoading(true);
      try {
        // Prefer the injected provider (independent AIDP), otherwise fall
        // back to the managed AIDP fetch used by aidp_search.
        const result = itemsProvider
          ? await itemsProvider(pageNum, DEFAULT_PAGE_SIZE)
          : await knowledgeBaseService.getAidpKnowledgeBases(
              pageNum,
              DEFAULT_PAGE_SIZE
            );

        const items: AidpKnowledgeBaseItem[] = result.value || [];

        // Total count reflects only KBs the caller can actually see
        // (the mgmt endpoint applies permission filtering server-side).
        setTotalCount(
          typeof result.total_count === "number"
            ? result.total_count
            : items.length
        );

        for (const item of items) {
          const id = String(item.kds_id);
          if (!nameMap.current.has(id)) {
            nameMap.current.set(id, item.kds_name || id);
          }
        }

        setPageItems(items);
        setCurrentPage(pageNum);
      } catch (error) {
        log.error("Failed to load AIDP knowledge bases:", error);
        message.error(t("toolConfig.aidp.selector.loadFailed"));
        setPageItems([]);
        setTotalCount(0);
      } finally {
        setLoading(false);
      }
    },
    [t, itemsProvider]
  );

  // ------------------------------------------------------------------
  // Load first page when modal opens
  // ------------------------------------------------------------------
  useEffect(() => {
    if (!isOpen) return;
    loadPage(1);
  }, [isOpen]); // eslint-disable-line react-hooks/exhaustive-deps

  // ------------------------------------------------------------------
  // Keyword filter (client-side on current page)
  // ------------------------------------------------------------------
  const filteredItems = useMemo(() => {
    const kw = keyword.trim().toLowerCase();
    if (!kw) return pageItems;
    return pageItems.filter((item) => {
      const n = String(item.kds_name || "").toLowerCase();
      const i = String(item.kds_id || "").toLowerCase();
      const d = String(item.description || "").toLowerCase();
      return n.includes(kw) || i.includes(kw) || d.includes(kw);
    });
  }, [pageItems, keyword]);

  // ------------------------------------------------------------------
  // Sync / Reload current page
  // ------------------------------------------------------------------
  const handleSync = async () => {
    if (onSync) {
      await onSync();
      await loadPage(currentPage);
      return;
    }
    loadPage(currentPage);
  };

  // ------------------------------------------------------------------
  // Toggle selection
  // ------------------------------------------------------------------
  const handleToggle = (item: AidpKnowledgeBaseItem, checked: boolean) => {
    const id = String(item.kds_id);
    if (checked) {
      if (tempSelectedIds.length >= maxSelect) {
        message.warning(
          t("toolConfig.aidp.selector.maxSelect", { count: maxSelect })
        );
        return;
      }
      nameMap.current.set(id, item.kds_name || id);
      setTempSelectedIds((prev) => [...prev, id]);
    } else {
      nameMap.current.delete(id);
      setTempSelectedIds((prev) => prev.filter((sid) => sid !== id));
    }
  };

  const selectedIds = new Set(tempSelectedIds);
  const selected = tempSelectedIds.map((id) => ({
    id,
    label: nameMap.current.get(id) || id,
  }));

  return (
    <ResourceDrawer
      title={title || t("toolConfig.aidp.selector.title")}
      open={isOpen}
      onClose={() => {
        isClosingRef.current = true;
        onClose();
      }}
      onConfirm={() => {
        isClosingRef.current = true;
        onConfirm({
          datasetIds: tempSelectedIds,
          displayNames: selected.map(({ label }) => label),
        });
      }}
      width="min(768px, 100vw)"
      bodyClassName={cn(styles.drawer, styles.knowledge)}
      confirmDisabled={tempSelectedIds.length === 0}
      searchPlaceholder={t("toolConfig.aidp.selector.searchPlaceholder")}
      keyword={keyword}
      onSearch={setKeyword}
      tagFilter={null}
      selected={selected}
      onRemoveSelected={(id) => {
        nameMap.current.delete(id);
        setTempSelectedIds((ids) =>
          ids.filter((selectedId) => selectedId !== id)
        );
      }}
      listTitle={t("resourcePicker.list.knowledge")}
      onRefresh={() => void handleSync()}
      refreshLoading={loading}
      paginationContent={
        <ResourcePagination
          total={totalCount}
          current={currentPage}
          pageSize={DEFAULT_PAGE_SIZE}
          disabled={loading}
          onPageChange={(page) => void loadPage(page)}
        />
      }
    >
      {loading && pageItems.length === 0 ? (
        <div className="flex justify-center py-12">
          <Spin />
        </div>
      ) : filteredItems.length === 0 ? (
        <Empty description={t("toolConfig.aidp.selector.empty")} />
      ) : (
        <ResourceCollection>
          {filteredItems.map((item) => {
            const id = String(item.kds_id);
            const checked = selectedIds.has(id);
            return (
              <ResourceItem
                key={id}
                item={{
                  key: id,
                  name: item.kds_name || id,
                  description: item.description || undefined,
                  badges: [id],
                  raw: item,
                }}
                selected={checked}
                disabled={!checked && selectedIds.size >= maxSelect}
                onToggle={() => handleToggle(item, !checked)}
              />
            );
          })}
        </ResourceCollection>
      )}
    </ResourceDrawer>
  );
}
