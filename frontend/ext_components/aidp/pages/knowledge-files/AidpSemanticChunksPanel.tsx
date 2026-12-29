// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import React, {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import { useTranslation } from "react-i18next";
import { useQueryClient } from "@tanstack/react-query";
import {
  Alert,
  App,
  Button,
  Checkbox,
  Dropdown,
  Empty,
  Input,
  Skeleton,
} from "antd";
import {
  DeleteOutlined,
  DownOutlined,
  PlusOutlined,
  ReloadOutlined,
  SearchOutlined,
  TagsOutlined,
} from "@ant-design/icons";

import type { AidpChunk } from "@/ext_components/aidp/shared/types/chunks";
import aidpKnowledgeService from "@/ext_components/aidp/shared/services/aidpKnowledgeService";
import { getAidpErrorMessage } from "@/ext_components/aidp/shared/utils/aidpErrorUtils";
import { useAidpQueryScope } from "@/ext_components/aidp/shared/hooks/useAidpQueryScope";
import AidpPagination from "@/ext_components/aidp/shared/components/AidpPagination";
import log from "@/lib/logger";
import AidpChunkCard from "./AidpChunkCard";
import AidpDocumentOutline from "./AidpDocumentOutline";
import {
  useAidpChunkOutlineSync,
  type WordOutline,
} from "./hooks/useAidpChunkOutlineSync";
import type { PdfNavigation } from "@/types/file";
import AidpChunkDrawer, {
  type AidpChunkDrawerMode,
  type AidpChunkFormPayload,
} from "./AidpChunkDrawer";
import AidpChunkDetailDrawer from "./AidpChunkDetailDrawer";
import AidpChunkDeleteModal from "./AidpChunkDeleteModal";
import AidpBatchMetadataDrawer from "./AidpBatchMetadataDrawer";
import AidpBatchMetadataDeleteModal from "./AidpBatchMetadataDeleteModal";
import AidpBatchTagModal from "./AidpBatchTagModal";
import {
  useAidpChunkSearch,
  useAidpFileChunks,
} from "./hooks/useAidpFileChunks";
import {
  useAidpChunkMetadata,
  type AidpKbBindingInput,
} from "./hooks/useAidpChunkMetadata";
import styles from "./AidpSemanticChunks.module.css";

const AIDP_CHUNK_PAGE_SIZE_DEFAULT = 20;
const AIDP_CHUNK_PAGE_SIZE_OPTIONS = [10, 20, 50, 100] as const;

interface AidpSemanticChunksPanelProps {
  navigation?: PdfNavigation;
  word?: WordOutline;
  kdsId: string;
  fileUuid: string;
  fileName: string;
  canEdit: boolean;
  /** KB detail binding passed down from the knowledge-base page. */
  binding?: AidpKbBindingInput | null;
}

interface ChunkDrawerState {
  mode: AidpChunkDrawerMode;
  chunk: AidpChunk | null;
}

/**
 * Semantic chunk management for one file.
 *
 * List browsing uses AIDP's server-side paging and page-scoped selection.
 * Content search uses a dedicated backend FusionSearch proxy constrained by
 * the current file name; it does not reuse the model-facing aidp_search tool.
 */
const AidpSemanticChunksPanel: React.FC<AidpSemanticChunksPanelProps> = ({
  navigation,
  word,
  kdsId,
  fileUuid,
  fileName,
  canEdit,
  binding,
}) => {
  const { t } = useTranslation();
  const { message } = App.useApp();
  const queryClient = useQueryClient();
  const scope = useAidpQueryScope();
  const [page, setPage] = useState(word?.position?.page ?? 1);
  const [pageSize, setPageSize] = useState(
    word?.position?.pageSize ?? AIDP_CHUNK_PAGE_SIZE_DEFAULT
  );
  const [search, setSearch] = useState("");
  const [debouncedSearch, setDebouncedSearch] = useState("");
  const [selectedIds, setSelectedIds] = useState<number[]>([]);
  const [batchMetadataOpen, setBatchMetadataOpen] = useState(false);
  const [batchMetadataDeleteOpen, setBatchMetadataDeleteOpen] = useState(false);
  const [batchTagsOpen, setBatchTagsOpen] = useState(false);
  const [batchMetadataSubmitting, setBatchMetadataSubmitting] = useState(false);
  const [detailId, setDetailId] = useState<number | null>(null);
  const [drawer, setDrawer] = useState<ChunkDrawerState | null>(null);
  // Set when editing was opened from the detail drawer: after save or cancel
  // the read-only detail comes back instead of dropping the user on the list.
  const [detailReturnId, setDetailReturnId] = useState<number | null>(null);
  const [deleteTargets, setDeleteTargets] = useState<number[] | null>(null);
  const [submitting, setSubmitting] = useState(false);

  const chunksQuery = useAidpFileChunks(kdsId, fileUuid, page, pageSize);
  const searchQuery = useAidpChunkSearch(
    kdsId,
    fileUuid,
    fileName,
    debouncedSearch
  );
  // Tags and user metadata come from the bound ontology domain; without a
  // binding the drawer keeps the plain text-only form.
  const { odId, metadataFields, retryMetadata } = useAidpChunkMetadata(binding);
  const chunks = useMemo(
    () => chunksQuery.data?.value ?? [],
    [chunksQuery.data]
  );
  const total = chunksQuery.data?.total_count ?? chunks.length;
  const hasMore = chunksQuery.data?.has_more ?? false;
  const totalReliable = chunksQuery.data?.total_reliable !== false;
  const searchActive = debouncedSearch.trim().length > 0;
  const activeQuery = searchActive ? searchQuery : chunksQuery;
  const { refetch } = activeQuery;
  const displayChunks = useMemo(
    () => activeQuery.data?.value ?? [],
    [activeQuery.data]
  );
  const offset = searchActive ? 0 : (page - 1) * pageSize;

  // The input is local; only a settled query reaches AIDP FusionSearch.
  useEffect(() => {
    const timer = window.setTimeout(() => {
      setDebouncedSearch(search);
    }, 300);
    return () => window.clearTimeout(timer);
  }, [search]);

  const activeErrorMessage = activeQuery.isError
    ? getAidpErrorMessage(
        activeQuery.error,
        t,
        t(
          searchActive
            ? "aidpKnowledge.chunksSearchFailed"
            : "aidpKnowledge.chunksLoadFailed"
        )
      )
    : undefined;

  // Selection belongs to the visible page only: a new page or file starts
  // with nothing selected instead of carrying an invisible range forward.
  // A file switch remounts this panel, so only page changes are handled here.
  const handlePageChange = useCallback((nextPage: number) => {
    setSelectedIds([]);
    setSearch("");
    setPage(nextPage);
  }, []);
  const handlePageSizeChange = useCallback((size: number) => {
    setSelectedIds([]);
    setSearch("");
    setPageSize(size);
    setPage(1);
  }, []);

  const { list: listRef, ...sync } = useAidpChunkOutlineSync({
    navigation,
    word,
    kdsId,
    fileUuid,
    chunks,
    page,
    pageSize,
    onPage: handlePageChange,
    paused: !!search.trim() || searchActive || !!selectedIds.length || !!drawer,
  });

  // Deleting the last chunks of a page must not leave the user on an empty
  // page when earlier chunks still exist.
  useEffect(() => {
    if (
      !chunksQuery.isSuccess ||
      chunksQuery.isFetching ||
      chunks.length ||
      page <= 1
    )
      return;
    const lastPage = totalReliable
      ? Math.max(1, Math.ceil(total / pageSize))
      : page - 1;
    // A microtask, not requestAnimationFrame: the correction must also run when
    // the tab is in the background and no animation frames are being painted.
    let cancelled = false;
    queueMicrotask(() => {
      if (cancelled) return;
      setSelectedIds([]);
      setPage(Math.min(page - 1, lastPage));
    });
    return () => {
      cancelled = true;
    };
  }, [
    chunksQuery.isSuccess,
    chunksQuery.isFetching,
    chunks.length,
    page,
    pageSize,
    total,
    totalReliable,
  ]);

  const displayedChunkIds = useMemo(
    () => displayChunks.map((chunk) => chunk.chunk_id),
    [displayChunks]
  );
  const allSelected =
    displayedChunkIds.length > 0 &&
    displayedChunkIds.every((chunkId) => selectedIds.includes(chunkId));
  const someSelected = selectedIds.length > 0 && !allSelected;

  const toggleChunk = useCallback((chunkId: number, selected: boolean) => {
    setSelectedIds((current) =>
      selected
        ? current.includes(chunkId)
          ? current
          : [...current, chunkId]
        : current.filter((id) => id !== chunkId)
    );
  }, []);

  const toggleAll = useCallback(
    (selected: boolean) => {
      setSelectedIds(selected ? displayedChunkIds : []);
    },
    [displayedChunkIds]
  );

  const refreshAfterWrite = useCallback(
    async (reconcileSelection = false) => {
      await Promise.all([
        queryClient.invalidateQueries({
          queryKey: [...scope.key, "chunks", kdsId, fileUuid],
          refetchType: "none",
        }),
        queryClient.invalidateQueries({
          queryKey: [...scope.key, "chunk-search", kdsId, fileUuid],
          refetchType: "none",
        }),
        queryClient.invalidateQueries({
          queryKey: [...scope.key, "file-structure", kdsId, fileUuid],
        }),
      ]);
      const refreshed = await refetch();
      if (reconcileSelection && refreshed.isSuccess) {
        const remainingIds = new Set(
          refreshed.data.value.map((chunk) => chunk.chunk_id)
        );
        setSelectedIds((current) =>
          current.filter((id) => remainingIds.has(id))
        );
      }
    },
    [fileUuid, kdsId, queryClient, refetch, scope.key]
  );

  // Search hits lack editable metadata and tags. Read the detail only on demand.
  const pendingAction = useRef<AbortController | null>(null);
  useEffect(
    () => () => pendingAction.current?.abort(),
    [kdsId, fileUuid, search]
  );

  const withChunkDetails = async (
    chunk: AidpChunk,
    action: (detail: AidpChunk) => void
  ) => {
    if (!searchActive) {
      action(chunk);
      return;
    }
    pendingAction.current?.abort();
    const request = new AbortController();
    pendingAction.current = request;
    let detail: AidpChunk;
    try {
      detail = await aidpKnowledgeService.getChunk(
        kdsId,
        chunk.chunk_id,
        request.signal
      );
    } catch (error) {
      if (!request.signal.aborted) {
        message.error(
          getAidpErrorMessage(
            error,
            t,
            t("aidpKnowledge.chunkDetailLoadFailed")
          )
        );
      }
      return;
    }
    if (!request.signal.aborted) action(detail);
  };

  const handleExportChunkMetadata = useCallback((chunk: AidpChunk) => {
    const payload = chunk.metadata_json ?? {};
    const blob = new Blob([JSON.stringify(payload, null, 2)], {
      type: "application/json;charset=utf-8",
    });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    try {
      link.href = url;
      link.download = `chunk-${chunk.chunk_id}-metadata.json`;
      document.body.appendChild(link);
      link.click();
    } finally {
      link.remove();
      URL.revokeObjectURL(url);
    }
  }, []);

  const saveChunkMetadata = useCallback(
    async (chunkId: number, payload: AidpChunkFormPayload) => {
      if ((!payload.metadataChanged && !payload.tagChanged) || odId === null) {
        return;
      }
      await aidpKnowledgeService.batchUpdateChunkMetadata(kdsId, {
        od_id: Number(odId),
        ...(payload.metadataChanged
          ? { metadata_json: payload.metadata_json }
          : {}),
        ...(payload.tagChanged ? { tag: payload.tag } : {}),
        chunk_id_list: [chunkId],
      });
    },
    [kdsId, odId]
  );

  const handleSave = useCallback(
    async (payload: AidpChunkFormPayload) => {
      if (!drawer) return;
      const targetId = drawer.chunk?.chunk_id;
      setSubmitting(true);
      const metadataWarning = t("aidpKnowledge.chunkMetadataSaveWarning");
      try {
        if (drawer.mode === "create") {
          const created = await aidpKnowledgeService.createChunk(kdsId, {
            file_uuid: fileUuid,
            chunk_text: payload.text,
          });
          const createdId = created.chunk_id;
          // The create endpoint carries text only; tags/metadata follow in a
          // second call. The chunk already exists, so a metadata failure is
          // reported as a warning instead of failing the whole save.
          if (payload.metadataChanged || payload.tagChanged) {
            try {
              await saveChunkMetadata(createdId, payload);
            } catch (metadataError) {
              log.warn("Chunk created but metadata save failed:", {
                chunkId: createdId,
                error: metadataError,
              });
              message.warning(
                t(metadataWarning, {
                  reason: getAidpErrorMessage(
                    metadataError,
                    t,
                    t("aidpKnowledge.chunkMetadataSaveFailed")
                  ),
                })
              );
            }
          }
        } else if (targetId !== undefined) {
          await aidpKnowledgeService.updateChunk(kdsId, targetId, {
            chunk_text: payload.text,
          });
          await saveChunkMetadata(targetId, payload);
        }
      } catch (error) {
        message.error(
          getAidpErrorMessage(error, t, t("aidpKnowledge.chunkSaveFailed"))
        );
        throw error;
      } finally {
        if (targetId !== undefined) {
          await queryClient.invalidateQueries({
            queryKey: [...scope.key, "chunk-detail", kdsId, targetId],
          });
        }
        await refreshAfterWrite(true);
        setSubmitting(false);
      }

      setDrawer(null);
      setDetailReturnId(null);
      if (detailReturnId !== null) setDetailId(detailReturnId);
      message.success(t("aidpKnowledge.chunkSaveSuccess"));

      if (drawer.mode === "create" && !searchActive) {
        try {
          // AIDP's total_count is the current page's row count, not a global
          // total, and page_size=1 errors on the real deployment, so probe
          // with full pages until a short page marks the end of the file.
          let lastCount = 0;
          for (let probe = 1; probe <= 50; probe += 1) {
            const data = await aidpKnowledgeService.listChunks(
              kdsId,
              fileUuid,
              probe,
              100
            );
            lastCount = (probe - 1) * 100 + data.value.length;
            if (!data.has_more || data.value.length === 0) break;
          }
          setSelectedIds([]);
          setPage(Math.max(1, Math.ceil(lastCount / pageSize)));
        } catch (error) {
          log.warn("Could not determine the last AIDP chunk page:", error);
        }
      }
    },
    [
      detailReturnId,
      drawer,
      fileUuid,
      kdsId,
      message,
      pageSize,
      queryClient,
      refreshAfterWrite,
      saveChunkMetadata,
      scope.key,
      searchActive,
      t,
    ]
  );

  const handleDelete = useCallback(async () => {
    if (!deleteTargets?.length) return;
    setSubmitting(true);
    try {
      await aidpKnowledgeService.removeChunks(kdsId, deleteTargets);
      message.success(t("aidpKnowledge.chunkDeleteSuccess"));
      setSelectedIds((current) =>
        current.filter((id) => !deleteTargets.includes(id))
      );
      if (detailId !== null && deleteTargets.includes(detailId)) {
        setDetailId(null);
      }
    } catch (error) {
      message.error(
        getAidpErrorMessage(error, t, t("aidpKnowledge.chunkDeleteFailed"))
      );
    } finally {
      await Promise.all([
        refreshAfterWrite(true),
        ...deleteTargets.map((id) =>
          queryClient.invalidateQueries({
            queryKey: [...scope.key, "chunk-detail", kdsId, id],
            refetchType: "none",
          })
        ),
      ]);
      setDeleteTargets(null);
      setSubmitting(false);
    }
  }, [
    deleteTargets,
    detailId,
    kdsId,
    message,
    queryClient,
    refreshAfterWrite,
    scope.key,
    t,
  ]);

  const openCreate = useCallback(() => {
    pendingAction.current?.abort();
    setDetailReturnId(null);
    setDrawer({ mode: "create", chunk: null });
  }, []);
  const openDelete = (ids: number[]) => {
    pendingAction.current?.abort();
    setDeleteTargets(ids);
  };
  const openEdit = useCallback((chunk: AidpChunk) => {
    setDetailReturnId(null);
    setDrawer({ mode: "edit", chunk });
  }, []);
  const openEditFromDetail = useCallback((chunk: AidpChunk) => {
    setDetailReturnId(chunk.chunk_id);
    setDetailId(null);
    setDrawer({ mode: "edit", chunk });
  }, []);
  const closeDrawer = useCallback(() => {
    setDrawer(null);
    if (detailReturnId !== null) {
      setDetailId(detailReturnId);
      setDetailReturnId(null);
    }
  }, [detailReturnId]);
  const closeDetail = useCallback(() => {
    setDetailId(null);
    setDetailReturnId(null);
  }, []);

  const loadingFirstPage = activeQuery.isPending;
  const refreshing = activeQuery.isFetching && !loadingFirstPage;
  const metadataEnabled = odId !== null;
  const moreMenuItems = [
    {
      key: "refresh",
      label: t("aidpKnowledge.refresh"),
      icon: <ReloadOutlined spin={refreshing} />,
    },
    ...(canEdit && metadataEnabled
      ? [
          { type: "divider" as const },
          {
            key: "batch-metadata",
            label: t("aidpKnowledge.batchMetadataTitle"),
            icon: <TagsOutlined />,
            disabled: selectedIds.length === 0 || metadataFields.length === 0,
          },
          {
            key: "batch-metadata-delete",
            label: t("aidpKnowledge.batchMetadataDeleteTitle"),
            icon: <DeleteOutlined />,
            disabled: selectedIds.length === 0 || metadataFields.length === 0,
          },
          {
            key: "batch-tags",
            label: t("aidpKnowledge.batchTagsTitle"),
            icon: <TagsOutlined />,
            disabled: selectedIds.length === 0,
          },
        ]
      : []),
  ];
  const handleMoreMenuClick = ({ key }: { key: string }) => {
    pendingAction.current?.abort();
    if (key === "refresh") {
      if (navigation || word) void sync.retry();
      void retryMetadata?.();
      void refetch();
    }
    if (key === "batch-metadata") {
      setBatchMetadataOpen(true);
    }
    if (key === "batch-metadata-delete") {
      setBatchMetadataDeleteOpen(true);
    }
    if (key === "batch-tags") {
      setBatchTagsOpen(true);
    }
  };
  const handleSaveBatchMetadata = useCallback(
    async (metadataJson: Record<string, string | number | null>) => {
      if (odId === null || selectedIds.length === 0) return;
      setBatchMetadataSubmitting(true);
      try {
        await aidpKnowledgeService.batchUpdateChunkMetadata(kdsId, {
          od_id: Number(odId),
          metadata_json: metadataJson,
          chunk_id_list: selectedIds,
        });
        message.success(t("aidpKnowledge.batchMetadataSaved"));
        setBatchMetadataOpen(false);
        setSelectedIds([]);
        void refetch();
      } catch (error) {
        message.error(
          getAidpErrorMessage(
            error,
            t,
            t("aidpKnowledge.chunkMetadataSaveFailed")
          )
        );
        throw error;
      } finally {
        setBatchMetadataSubmitting(false);
      }
    },
    [kdsId, message, odId, refetch, selectedIds, t]
  );

  const handleDeleteBatchMetadata = useCallback(
    async (keys: string[]) => {
      if (odId === null || selectedIds.length === 0 || keys.length === 0)
        return;
      setBatchMetadataSubmitting(true);
      try {
        await aidpKnowledgeService.batchUpdateChunkMetadata(kdsId, {
          od_id: Number(odId),
          metadata_json: Object.fromEntries(keys.map((key) => [key, null])),
          chunk_id_list: selectedIds,
        });
        message.success(t("aidpKnowledge.batchMetadataDeleteSaved"));
        setBatchMetadataDeleteOpen(false);
        setSelectedIds([]);
        void refetch();
      } catch (error) {
        message.error(
          getAidpErrorMessage(
            error,
            t,
            t("aidpKnowledge.batchMetadataDeleteFailed")
          )
        );
        throw error;
      } finally {
        setBatchMetadataSubmitting(false);
      }
    },
    [kdsId, message, odId, refetch, selectedIds, t]
  );

  const handleSaveBatchTags = useCallback(
    async (tags: string[]) => {
      if (odId === null || selectedIds.length === 0) return;
      setBatchMetadataSubmitting(true);
      try {
        await aidpKnowledgeService.batchUpdateChunkMetadata(kdsId, {
          od_id: Number(odId),
          tag: tags,
          chunk_id_list: selectedIds,
        });
        message.success(t("aidpKnowledge.batchTagsSaved"));
        setBatchTagsOpen(false);
        setSelectedIds([]);
        void refetch();
      } catch (error) {
        message.error(
          getAidpErrorMessage(error, t, t("aidpKnowledge.batchTagsFailed"))
        );
        throw error;
      } finally {
        setBatchMetadataSubmitting(false);
      }
    },
    [kdsId, message, odId, refetch, selectedIds, t]
  );

  const handleSearchChange = (value: string) => {
    setSearch(value);
    setSelectedIds([]);
  };

  const panel = (
    <div className={styles.panel}>
      <div className={styles.toolbar}>
        <div className={styles.toolbarLeft}>
          {canEdit && (
            <Checkbox
              checked={allSelected}
              indeterminate={someSelected}
              disabled={displayChunks.length === 0}
              onChange={(event) => toggleAll(event.target.checked)}
            >
              {t("aidpKnowledge.chunksSelectAll")}
            </Checkbox>
          )}
        </div>
        <Input
          allowClear
          className={styles.searchInput}
          prefix={<SearchOutlined />}
          placeholder={t("aidpKnowledge.chunkSearchPlaceholder")}
          value={search}
          onChange={(event) => handleSearchChange(event.target.value)}
          aria-label={t("aidpKnowledge.chunkSearchPlaceholder")}
        />
        <div className={styles.toolbarActions}>
          {canEdit && (
            <Button type="primary" icon={<PlusOutlined />} onClick={openCreate}>
              {t("aidpKnowledge.chunkAdd")}
            </Button>
          )}
          {canEdit && (
            <Button
              disabled={selectedIds.length === 0}
              onClick={() => openDelete(selectedIds)}
            >
              {t("aidpKnowledge.chunkDelete")}
            </Button>
          )}
          <Dropdown
            trigger={["click"]}
            menu={{
              items: moreMenuItems,
              onClick: handleMoreMenuClick,
            }}
          >
            <Button>
              <span className={styles.moreLabel}>
                {t("aidpKnowledge.chunkMore")}
                <DownOutlined />
              </span>
            </Button>
          </Dropdown>
        </div>
      </div>

      {retryMetadata && (
        <Alert
          type="warning"
          showIcon
          title={t("aidpKnowledge.fileMetadataLoadFailed")}
          className="mb-2"
        />
      )}

      {activeErrorMessage && (
        <Alert
          type="error"
          showIcon
          title={activeErrorMessage}
          className="mb-2"
          action={
            <Button size="small" onClick={() => void refetch()}>
              {t("aidpKnowledge.chunksRetry")}
            </Button>
          }
        />
      )}

      {sync.structureError && (
        <Alert
          type="warning"
          title={t("aidpKnowledge.structureFailed")}
          action={
            <Button size="small" onClick={() => void sync.retry()}>
              {t("aidpKnowledge.chunksRetry")}
            </Button>
          }
        />
      )}
      <div className={styles.list} ref={listRef}>
        {loadingFirstPage ? (
          <div className="py-2">
            <Skeleton active paragraph={{ rows: 4 }} />
          </div>
        ) : displayChunks.length === 0 ? (
          <div className={styles.emptyState}>
            {!activeErrorMessage && (
              <Empty
                description={t(
                  searchActive
                    ? "aidpKnowledge.chunksSearchEmpty"
                    : "aidpKnowledge.chunksEmpty"
                )}
              />
            )}
          </div>
        ) : (
          displayChunks.map((chunk, index) => (
            <AidpChunkCard
              key={chunk.chunk_id}
              kdsId={kdsId}
              chunk={chunk}
              index={offset + index + 1}
              selected={selectedIds.includes(chunk.chunk_id)}
              current={sync.focus.id === chunk.chunk_id}
              canEdit={canEdit}
              onSelectChange={(selected) =>
                toggleChunk(chunk.chunk_id, selected)
              }
              onOpen={() => {
                pendingAction.current?.abort();
                setDetailId(chunk.chunk_id);
              }}
              onEdit={() => void withChunkDetails(chunk, openEdit)}
              onDelete={() => openDelete([chunk.chunk_id])}
              metadataEnabled={metadataEnabled}
              metadataFields={metadataFields}
              onExportMetadata={() =>
                void withChunkDetails(chunk, handleExportChunkMetadata)
              }
            />
          ))
        )}
      </div>

      {!searchActive && !loadingFirstPage && chunks.length > 0 && (
        <div className={styles.pagination}>
          <AidpPagination
            currentPage={page}
            pageSize={pageSize}
            pageSizeOptions={[...AIDP_CHUNK_PAGE_SIZE_OPTIONS]}
            total={total}
            totalReliable={totalReliable}
            hasMore={hasMore}
            onPageChange={(next) => {
              if (next !== page) sync.beforePageChange();
              handlePageChange(next);
            }}
            onPageSizeChange={(size) => {
              sync.beforePageChange();
              handlePageSizeChange(size);
            }}
          />
        </div>
      )}

      <AidpChunkDrawer
        open={drawer !== null}
        mode={drawer?.mode ?? "create"}
        chunk={drawer?.chunk ?? null}
        submitting={submitting}
        odId={odId}
        metadataFields={metadataFields}
        onClose={closeDrawer}
        onSubmit={handleSave}
      />

      <AidpChunkDetailDrawer
        open={detailId !== null}
        kdsId={kdsId}
        chunkId={detailId}
        pageChunks={displayChunks}
        offset={offset}
        canEdit={canEdit}
        metadataFields={metadataFields}
        onClose={closeDetail}
        onNavigate={setDetailId}
        onEdit={openEditFromDetail}
      />

      <AidpChunkDeleteModal
        open={deleteTargets !== null}
        count={deleteTargets?.length ?? 0}
        submitting={submitting}
        onCancel={() => setDeleteTargets(null)}
        onConfirm={() => void handleDelete()}
      />

      <AidpBatchMetadataDrawer
        open={batchMetadataOpen}
        chunkCount={selectedIds.length}
        metadataFields={metadataFields}
        submitting={batchMetadataSubmitting}
        formKey={`chunks:${selectedIds.join(",")}:${odId ?? "none"}`}
        onClose={() => {
          if (!batchMetadataSubmitting) setBatchMetadataOpen(false);
        }}
        onSave={handleSaveBatchMetadata}
      />

      <AidpBatchMetadataDeleteModal
        open={batchMetadataDeleteOpen}
        metadataFields={metadataFields}
        count={selectedIds.length}
        mode="chunk"
        submitting={batchMetadataSubmitting}
        onClose={() => {
          if (!batchMetadataSubmitting) setBatchMetadataDeleteOpen(false);
        }}
        onSubmit={handleDeleteBatchMetadata}
      />

      <AidpBatchTagModal
        open={batchTagsOpen}
        odId={odId}
        count={selectedIds.length}
        mode="chunk"
        submitting={batchMetadataSubmitting}
        onClose={() => {
          if (!batchMetadataSubmitting) setBatchTagsOpen(false);
        }}
        onSubmit={handleSaveBatchTags}
      />
    </div>
  );
  if (!navigation && !word) return panel;
  return (
    <div
      className={styles.chunkWorkspace}
      role="tabpanel"
      aria-label={t("aidpKnowledge.chunksTab")}
    >
      {panel}
      {sync.nodes.length > 0 && (
        <AidpDocumentOutline
          nodes={sync.nodes}
          selected={sync.focus.node}
          disabled={sync.disabled}
          onSelect={sync.select}
        />
      )}
    </div>
  );
};

export default AidpSemanticChunksPanel;
