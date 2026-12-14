// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { Checkbox } from "antd";
import {
  Pencil,
  CircleAlert,
  Trash2,
  ShieldCheck,
  Search,
  PackageOpen,
  ChevronLeft,
  ChevronRight,
  Loader2,
} from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import { cn } from "@/lib/utils";

import { MODEL_SOURCES } from "@/const/modelConfig";
import { ModelOption, ModelType, ModelSource } from "@/types/modelConfig";
import { Can } from "@/components/permission/Can";
import {
  STATUS_DOT_CLASS,
  TYPE_BADGE_CLASS,
  TYPE_LABEL_KEY_MAP,
} from "./modelTypeUi";

/**
 * v2.6.1 redesign (v0 design): the model library as a custom list built on
 * the project's shadcn/ui primitives — quiet table header, lightweight rows
 * (name + default badge, type badge, provider, connectivity dot, icon
 * actions with tooltips) and custom pagination.
 */

/**
 * Adaptive pagination. The library section fills the remaining viewport
 * height and the row list scrolls internally, so a fixed page size either
 * under-fills tall screens (empty gap below the last row) or forces
 * scrolling on short ones. Derive the page size from the measured scroll
 * viewport instead. Bounds keep the layout sane: never fewer than
 * MIN_PAGE_SIZE rows (tiny viewports, matches the previous fixed size),
 * never more than MAX_PAGE_SIZE (huge viewports).
 */
const MIN_PAGE_SIZE = 8;
const MAX_PAGE_SIZE = 50;
const FALLBACK_ROW_HEIGHT = 64;

function modelKey(model: ModelOption): string {
  return `${model.id}:${model.type}`;
}

/** Derive the page size from measured geometry. Exported for unit tests. */
export function computePageSize(
  viewportHeight: number,
  rowHeight: number,
  headerHeight: number
): number {
  if (!viewportHeight || !rowHeight) return MIN_PAGE_SIZE;
  const usable = Math.max(0, viewportHeight - headerHeight);
  const rows = Math.floor(usable / rowHeight);
  return Math.min(MAX_PAGE_SIZE, Math.max(MIN_PAGE_SIZE, rows));
}

const STATUS_LABEL_KEYS: Record<string, string> = {
  available: "model.status.available",
  unavailable: "model.status.unavailable",
  detecting: "model.status.detecting",
  not_detected: "model.status.notDetected",
};

const STATUS_FALLBACK_LABELS: Record<string, string> = {
  available: "已连通",
  unavailable: "连接失败",
  detecting: "检测中",
  not_detected: "未检测",
};

export function ModelLibraryList({
  models,
  defaultSlotMap,
  actions,
  onDeleteSelected,
  deleting,
  onCheck,
  onEdit,
  onDelete,
}: {
  models: ModelOption[];
  /** displayName -> slot keys this model occupies (drives the 默认 badge). */
  defaultSlotMap: Record<string, string[]>;
  actions?: ReactNode;
  onDeleteSelected: (models: ModelOption[]) => void;
  deleting?: boolean;
  onCheck: (
    displayName: string,
    modelType: ModelType,
    signal?: AbortSignal
  ) => void | Promise<void>;
  onEdit: (model: ModelOption) => void;
  onDelete: (model: ModelOption) => void;
}) {
  const { t } = useTranslation();
  const [query, setQuery] = useState("");
  const [typeFilter, setTypeFilter] = useState<ModelType | "all">("all");
  const [sourceFilter, setSourceFilter] = useState<ModelSource | "all">("all");
  const [page, setPage] = useState(1);
  const [selectedKeys, setSelectedKeys] = useState(() => new Set<string>());
  const [batchChecking, setBatchChecking] = useState(false);
  const batchController = useRef<AbortController | null>(null);
  useEffect(() => () => batchController.current?.abort(), []);

  /* ---------- Adaptive pagination (see computePageSize) ---------- */
  const scrollRef = useRef<HTMLDivElement>(null);
  const [viewportHeight, setViewportHeight] = useState(0);
  const [rowHeight, setRowHeight] = useState(FALLBACK_ROW_HEIGHT);
  const [headerHeight, setHeaderHeight] = useState(0);

  const typeOptions: ModelType[] = useMemo(
    () => Object.keys(TYPE_LABEL_KEY_MAP) as ModelType[],
    []
  );

  const sourceOptions: ModelSource[] = useMemo(
    () => Object.values(MODEL_SOURCES),
    []
  );

  const filtered = useMemo(() => {
    const kw = query.trim().toLowerCase();
    return models.filter((m) => {
      if (typeFilter !== "all" && m.type !== typeFilter) return false;
      if (sourceFilter !== "all" && m.source !== sourceFilter) return false;
      if (kw) {
        const hay = [m.name, m.displayName, m.apiUrl]
          .filter(Boolean)
          .join(" ")
          .toLowerCase();
        if (!hay.includes(kw)) return false;
      }
      return true;
    });
  }, [models, query, typeFilter, sourceFilter]);

  const pageSize = useMemo(
    () => computePageSize(viewportHeight, rowHeight, headerHeight),
    [viewportHeight, rowHeight, headerHeight]
  );

  const totalPages = Math.max(1, Math.ceil(filtered.length / pageSize));

  // Reset to page 1 whenever the filters change, and clamp when the data
  // shrinks so the current page never overflows.
  useEffect(() => {
    setPage(1);
  }, [query, typeFilter, sourceFilter]);

  useEffect(() => {
    setPage((p) => Math.min(p, totalPages));
  }, [totalPages]);

  const start = (page - 1) * pageSize;
  const paged = filtered.slice(start, start + pageSize);
  const selected = models.filter((model) => selectedKeys.has(modelKey(model)));
  const checkable = selected.filter(
    (model) => model.connect_status !== "detecting"
  );
  const selectedOnPage = paged.filter((model) =>
    selectedKeys.has(modelKey(model))
  ).length;

  function selectModels(items: ModelOption[], checked: boolean) {
    setSelectedKeys((previous) => {
      const next = new Set(previous);
      for (const model of items) {
        if (checked) next.add(modelKey(model));
        else next.delete(modelKey(model));
      }
      return next;
    });
  }

  async function checkSelected() {
    if (deleting || batchController.current || checkable.length === 0) {
      return;
    }
    const controller = new AbortController();
    batchController.current = controller;
    setBatchChecking(true);
    try {
      await Promise.allSettled(
        checkable.map(async (model) =>
          onCheck(model.displayName, model.type, controller.signal)
        )
      );
    } finally {
      batchController.current = null;
      if (!controller.signal.aborted) setBatchChecking(false);
    }
  }

  // Measure the scroll viewport, the first rendered row, and the (desktop
  // only) header so the page size follows the actual available height.
  // Re-measuring on data changes also covers models loading after mount and
  // rows growing taller when they stack on narrow viewports.
  useEffect(() => {
    const el = scrollRef.current;
    if (!el || typeof ResizeObserver === "undefined") return;
    const measure = () => {
      setViewportHeight(el.clientHeight);
      const row = el.querySelector<HTMLElement>("[data-model-row]");
      if (row) setRowHeight(row.offsetHeight || FALLBACK_ROW_HEIGHT);
      const header = el.querySelector<HTMLElement>("[data-model-row-header]");
      if (header) setHeaderHeight(header.offsetHeight);
    };
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(el);
    return () => observer.disconnect();
  }, []);

  useEffect(() => {
    const el = scrollRef.current;
    if (!el) return;
    const row = el.querySelector<HTMLElement>("[data-model-row]");
    if (row) setRowHeight(row.offsetHeight || FALLBACK_ROW_HEIGHT);
    const header = el.querySelector<HTMLElement>("[data-model-row-header]");
    if (header) setHeaderHeight(header.offsetHeight);
  }, [filtered.length]);

  return (
    <div className="flex h-full min-h-0 flex-1 flex-col gap-4">
      <div className="flex shrink-0 flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-baseline gap-2">
          <h3 className="text-base font-semibold text-foreground">
            {t("modelConfig.section.modelLibrary")}
          </h3>
          <span className="text-xs text-muted-foreground">
            {t("modelConfig.section.modelLibraryHint")}
          </span>
          <Badge variant="secondary" className="tabular-nums text-[10px] font-normal">
            {models.length}
          </Badge>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {actions}
          {selected.length > 0 && (
            <>
              <Can permission="model:delete">
                <Button
                  size="sm"
                  variant="outline"
                  className="text-destructive hover:text-destructive"
                  disabled={batchChecking || deleting}
                  onClick={() => onDeleteSelected(selected)}
                >
                  <Trash2 className="size-4" />
                  {t("common.delete", { defaultValue: "删除" })}
                </Button>
              </Can>
              <Button
                size="sm"
                variant="outline"
                disabled={batchChecking || deleting || checkable.length === 0}
                aria-busy={batchChecking}
                onClick={checkSelected}
              >
                {batchChecking ? (
                  <Loader2 className="size-4 animate-spin" />
                ) : (
                  <ShieldCheck className="size-4" />
                )}
                {t("modelConfig.list.checkSelected", { defaultValue: "检测" })}
              </Button>
            </>
          )}
        </div>
      </div>
      {/* ---------- Toolbar (fixed) ---------- */}
      <div className="flex shrink-0 flex-col gap-3 sm:flex-row sm:items-center">
        <div className="relative flex-1">
          <Search className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-muted-foreground" />
          <Input
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder={t("modelConfig.search.placeholder", {
              defaultValue: "搜索模型名 / 自定义名称 / API 地址",
            })}
            className="pl-9"
          />
        </div>
        <Select
          value={typeFilter}
          onValueChange={(v) => setTypeFilter(v as ModelType | "all")}
        >
          <SelectTrigger className="w-full sm:w-44">
            <SelectValue
              placeholder={t("model.filter.allTypes", {
                defaultValue: "全部类型",
              })}
            />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value="all">
              {t("model.filter.allTypes", { defaultValue: "全部类型" })}
            </SelectItem>
            {typeOptions.map((v) => (
              <SelectItem key={v} value={v}>
                {t(`model.type.${TYPE_LABEL_KEY_MAP[v] ?? v}`, {
                  defaultValue: v,
                })}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
        <Select
          value={sourceFilter}
          onValueChange={(v) => setSourceFilter(v as ModelSource | "all")}
        >
          <SelectTrigger className="w-full sm:w-44">
            <SelectValue
              placeholder={t("model.filter.allSources", {
                defaultValue: "全部服务商",
              })}
            />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value="all">
              {t("model.filter.allSources", { defaultValue: "全部服务商" })}
            </SelectItem>
            {sourceOptions.map((v) => (
              <SelectItem key={v} value={v}>
                {v}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
      </div>

      {/* ---------- List (internal scroll area) ---------- */}
      <div
        ref={scrollRef}
        data-model-list-scroll
        className="min-h-[240px] flex-1 overflow-y-auto rounded-xl border"
      >
        {/* Header (desktop only) */}
        <div
          data-model-row-header
          className="hidden items-center gap-3 border-b bg-secondary/50 px-4 py-2.5 text-xs font-medium text-muted-foreground md:flex"
        >
          <div className="flex w-64 shrink-0 items-center gap-2">
            <Checkbox
              aria-label={t("modelConfig.list.selectPage")}
              disabled={batchChecking || deleting || paged.length === 0}
              checked={paged.length > 0 && selectedOnPage === paged.length}
              indeterminate={selectedOnPage > 0 && selectedOnPage < paged.length}
              onChange={(event) => selectModels(paged, event.target.checked)}
            />
            {t("modelConfig.table.col.model", { defaultValue: "模型" })}
          </div>
          <span className="w-40 shrink-0">
            {t("modelConfig.table.col.type", { defaultValue: "类型" })}
          </span>
          <span className="w-32 shrink-0">
            {t("modelConfig.table.col.source", { defaultValue: "服务商" })}
          </span>
          <span className="flex-1">
            {t("modelConfig.table.col.connectStatus", { defaultValue: "状态" })}
          </span>
          <span className="w-32 shrink-0 text-right">
            {t("modelConfig.table.col.actions", { defaultValue: "操作" })}
          </span>
        </div>

        <div className="divide-y">
          {paged.map((m) => (
            <ModelRow
              key={modelKey(m)}
              model={m}
              isDefault={!!(defaultSlotMap[m.displayName] || []).length}
              selected={selectedKeys.has(modelKey(m))}
              selectionDisabled={batchChecking || !!deleting}
              onSelect={(checked) => selectModels([m], checked)}
              onCheck={() => void onCheck(m.displayName, m.type)}
              onEdit={() => onEdit(m)}
              onDelete={() => onDelete(m)}
            />
          ))}

          {filtered.length === 0 && (
            <div className="flex flex-col items-center justify-center gap-3 py-16 text-center">
              <PackageOpen className="size-8 text-muted-foreground/40" />
              <p className="text-sm text-muted-foreground">
                {models.length === 0
                  ? t("modelConfig.list.emptyLibrary", {
                      defaultValue: "模型库为空，先添加模型吧",
                    })
                  : t("modelConfig.list.emptyFilter", {
                      defaultValue: "未找到匹配的模型",
                    })}
              </p>
            </div>
          )}
        </div>
      </div>

      {/* ---------- Pagination (fixed) ---------- */}
      {(filtered.length > 0 || selected.length > 0) && (
        <div className="flex shrink-0 flex-col items-center justify-between gap-3 sm:flex-row">
          <div className="flex flex-wrap items-center gap-3">
            <p className="text-xs text-muted-foreground">
              {t("modelConfig.pagination.pageInfo", {
                total: filtered.length,
                page,
                totalPages,
                defaultValue: `共 ${filtered.length} 个模型，第 ${page}/${totalPages} 页`,
              })}
            </p>
            {selected.length > 0 && (
              <span
                className="text-sm text-muted-foreground"
                aria-live="polite"
              >
                {t("modelConfig.addDialog.selectedCount", {
                  selectedCount: selected.length,
                  defaultValue: `已选 ${selected.length} 个模型`,
                })}
              </span>
            )}
          </div>
          <div className="flex items-center gap-1">
            <Button
              size="sm"
              variant="outline"
              disabled={page <= 1}
              onClick={() => setPage((p) => Math.max(1, p - 1))}
            >
              <ChevronLeft className="size-4" />
              {t("modelConfig.pagination.prev", { defaultValue: "上一页" })}
            </Button>
            <div className="flex items-center gap-1">
              {Array.from({ length: totalPages }, (_, i) => i + 1).map((p) => (
                <Button
                  key={p}
                  size="icon"
                  variant={p === page ? "default" : "ghost"}
                  className="size-8 text-xs"
                  onClick={() => setPage(p)}
                >
                  {p}
                </Button>
              ))}
            </div>
            <Button
              size="sm"
              variant="outline"
              disabled={page >= totalPages}
              onClick={() => setPage((p) => Math.min(totalPages, p + 1))}
            >
              {t("modelConfig.pagination.next", { defaultValue: "下一页" })}
              <ChevronRight className="size-4" />
            </Button>
          </div>
        </div>
      )}
    </div>
  );
}

function ModelRow({
  model,
  isDefault,
  selected,
  selectionDisabled,
  onSelect,
  onCheck,
  onEdit,
  onDelete,
}: {
  model: ModelOption;
  isDefault: boolean;
  selected: boolean;
  selectionDisabled: boolean;
  onSelect: (checked: boolean) => void;
  onCheck: () => void;
  onEdit: () => void;
  onDelete: () => void;
}) {
  const { t } = useTranslation();
  const checking = model.connect_status === "detecting";
  const status = model.connect_status ?? "not_detected";
  const dotCls = STATUS_DOT_CLASS[status] ?? "bg-slate-300";
  const statusLabel = t(STATUS_LABEL_KEYS[status] ?? status, {
    defaultValue: STATUS_FALLBACK_LABELS[status] ?? status,
  });

  return (
    <div
      data-model-row
      className="flex flex-col gap-3 px-4 py-3 transition-colors hover:bg-secondary/40 md:flex-row md:items-center md:gap-3"
    >
      {/* Model name */}
      <div className="flex min-w-0 items-center gap-2 md:w-64 md:shrink-0">
        <Checkbox
          aria-label={t("modelConfig.list.selectModel", {
            name: model.displayName || model.name,
            defaultValue: `选择 ${model.displayName || model.name}`,
          })}
          checked={selected}
          disabled={selectionDisabled}
          onChange={(event) => onSelect(event.target.checked)}
        />
        <div className="flex min-w-0 flex-col">
          <span className="flex min-w-0 items-center gap-2">
            <span
              data-testid="model-display-name"
              className="truncate font-medium text-foreground"
            >
              {model.displayName || model.name}
            </span>
            {isDefault && (
              <Badge
                variant="secondary"
                className="shrink-0 bg-primary/10 px-1.5 text-[10px] font-normal text-primary hover:bg-primary/10"
              >
                {t("modelConfig.list.defaultBadge", {
                  defaultValue: "默认",
                })}
              </Badge>
            )}
          </span>
          <span className="truncate font-mono text-xs text-muted-foreground">
            {model.name}
          </span>
          {model.grantScope && (
            <span className="truncate text-xs text-muted-foreground">
              {t("resourceGrant.scope")} · {model.grantScope === "all"
                ? t("resourceGrant.everyone")
                : model.grantGroupNames?.join(t("resourceGrant.separator")) || t("resourceGrant.modelNoGroups")}
            </span>
          )}
        </div>
      </div>

      {/* Type */}
      <div className="md:w-40 md:shrink-0">
        <Badge
          variant="secondary"
          className={cn(
            "border-0 text-xs font-normal",
            TYPE_BADGE_CLASS[model.type]
          )}
        >
          {t(`model.type.${TYPE_LABEL_KEY_MAP[model.type] ?? model.type}`, {
            defaultValue: model.type,
          })}
        </Badge>
      </div>

      {/* Source */}
      <div className="md:w-32 md:shrink-0">
        <span className="text-sm text-muted-foreground">{model.source}</span>
      </div>

      {/* Status */}
      <div className="flex flex-1 items-center gap-1.5">
        {checking ? (
          <span className="flex items-center gap-1.5 text-xs text-muted-foreground">
            <Loader2 className="size-3 animate-spin" />
            {statusLabel}
          </span>
        ) : (
          <Tooltip>
            <TooltipTrigger asChild>
              <span
                tabIndex={0}
                className="flex items-center gap-1.5 text-xs text-muted-foreground"
              >
                <span className={`size-2 rounded-full ${dotCls}`} />
                {statusLabel}
              </span>
            </TooltipTrigger>
            <TooltipContent>{t("model.status.lastCheckHint")}</TooltipContent>
          </Tooltip>
        )}
      </div>

      {/* Actions — edit/delete gated by #4008 RBAC; the probe stays open to
          any tenant user (probe endpoints are auth-only). */}
      <div className="flex shrink-0 items-center gap-0.5 md:w-32 md:justify-end">
        <RowAction
          label={t("modelConfig.list.checkConnectivity", {
            defaultValue: "检测连通性",
          })}
          onClick={onCheck}
          disabled={checking}
        >
          <ShieldCheck className="size-4" />
        </RowAction>
        <Can permission="model:update">
          <RowAction
            label={
              model.migrationStatus === "failed" ||
              model.migrationReviewRequired
                ? `${t("common.edit")} · ${t(model.migrationStatus === "failed" ? "modelMigration.failed" : "modelMigration.pending")}`
                : t("common.edit", { defaultValue: "编辑" })
            }
            onClick={onEdit}
          >
            <span className="relative inline-flex">
              <Pencil className="size-4" />
              {(model.migrationStatus === "failed" ||
                model.migrationReviewRequired) && (
                <CircleAlert
                  aria-hidden="true"
                  className="absolute -right-1 -top-1 !size-2.5 fill-background text-destructive"
                />
              )}
            </span>
          </RowAction>
        </Can>
        <Can permission="model:delete">
          <RowAction
            label={t("common.delete", { defaultValue: "删除" })}
            onClick={onDelete}
            destructive
          >
            <Trash2 className="size-4" />
          </RowAction>
        </Can>
      </div>
    </div>
  );
}

function RowAction({
  label,
  onClick,
  disabled,
  destructive,
  children,
}: {
  label: string;
  onClick: () => void;
  disabled?: boolean;
  destructive?: boolean;
  children: React.ReactNode;
}) {
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <Button
          size="icon"
          variant="ghost"
          disabled={disabled}
          onClick={onClick}
          className={cn(
            "size-8",
            destructive && "text-destructive hover:text-destructive"
          )}
        >
          {children}
          <span className="sr-only">{label}</span>
        </Button>
      </TooltipTrigger>
      <TooltipContent>{label}</TooltipContent>
    </Tooltip>
  );
}
