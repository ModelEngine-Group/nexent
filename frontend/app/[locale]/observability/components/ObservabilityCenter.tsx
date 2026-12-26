// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { useLayoutEffect, useRef, useState } from "react";
import { useOptionalDiagnosis } from "@/hooks/evolution/diagnosis";
import { useReplySelection } from "./ReplySelection";
import type { TraceSource } from "@/types/evolution";
import Link from "next/link";
import {
  DatePicker,
  Dropdown,
  Popover,
  Tooltip,
  Button,
  Table,
  Pagination,
} from "antd";
import type { ColumnsType } from "antd/es/table";
import {
  ChevronDown,
  ChevronRight,
  Clock3,
  Filter,
  RefreshCw,
  Trash2,
} from "lucide-react";
import dayjs from "dayjs";
import utc from "dayjs/plugin/utc";
import timezone from "dayjs/plugin/timezone";
import { useTranslation } from "react-i18next";
import type { User } from "@/types/auth";
import { effectiveRoles, isSuperAdmin as isSuperAdminRole } from "@/lib/roles";
import type {
  DirectoryField,
  DirectoryOption,
  RecordsRequest,
  TrajectoryFilters,
  TrajectoryFilterStatus,
  TrajectoryRecord,
  TrajectoryListState,
  StepSearchOrigin,
} from "@/types/trajectory";
import { useTrajectoryRecords } from "@/hooks/trajectory/useTrajectoryRecords";
import {
  formatMetric,
  formatTraceTime,
  recordKey,
  resetFilters,
} from "@/lib/trajectory";
import { AgentVersion } from "./AgentVersion";
import { TrajectoryFilterBar } from "./TrajectoryFilterBar";
import { DirectoryFilter } from "./DirectoryFilter";
import { TrajectorySummary } from "./TrajectorySummary";
import { TrajectoryError } from "./TrajectoryFeedback";
import { TrajectoryDrawer, ExecutionDrawer } from "./TrajectoryDrawer";
import { StepSearchDrawer } from "./StepSearchDrawer";
import { CleanupDialog } from "./CleanupDialog";
import { CleanupScheduleDialog } from "./CleanupScheduleDialog";
import { TrajectoryStatus } from "./TrajectoryPresentation";

dayjs.extend(utc);
dayjs.extend(timezone);

export function ObservabilityCenter({ user }: { user: User }) {
  const { t, i18n } = useTranslation();
  const isSuperAdmin = isSuperAdminRole(user);
  const scope = JSON.stringify([user.id, user.tenantId, effectiveRoles(user)]);
  const diagnosis = useOptionalDiagnosis();
  const panel = useRef<HTMLElement>(null);
  const params = new URLSearchParams(window.location.search);
  const [linkedReply] = useState(() => {
    const id = params.get("conversation_id");
    const message = Number(params.get("assistant_message_id"));
    const revision = Number(params.get("reply_revision"));
    if (
      id &&
      Number.isSafeInteger(message) &&
      message > 0 &&
      Number.isSafeInteger(revision) &&
      revision > 0
    )
      return { id, message, revision };
  });
  const [saved] = useState(() =>
    !linkedReply && diagnosis?.origin?.scope === scope
      ? diagnosis.origin
      : undefined
  );
  const restored = useRef(false);
  const initial = (): TrajectoryFilters =>
    isSuperAdmin ? {} : { tenant_id: user.tenantId };
  const [filters, setFilters] = useState<TrajectoryFilters>(() => {
    if (saved) return saved.filters;
    const agent_id = params.get("agent_id");
    const version = params.get("agent_version_no");
    const conversation_id = params.get("conversation_id");
    return {
      ...initial(),
      agent_id: agent_id ?? undefined,
      agent_version_no: agent_id && version ? Number(version) : undefined,
      conversation_id: conversation_id ?? undefined,
    };
  });
  const [chosenReply, setReply] = useState<TraceSource>();
  const [expanded, setExpanded] = useState<string[] | undefined>(
    saved?.expanded
  );
  const [roundPages, setRoundPages] = useState<Record<string, number>>(
    saved?.roundPages ?? {}
  );
  const [directoryLabels, setDirectoryLabels] = useState<
    Partial<Record<DirectoryField, string>>
  >(saved?.directoryLabels ?? {});
  const [search, setSearch] = useState(
    saved?.search ?? filters.conversation_id ?? ""
  );
  const [advancedOpen, setAdvancedOpen] = useState(
    saved?.advancedOpen ?? false
  );
  const [paging, setPaging] = useState(
    saved?.paging ?? { page: 1, page_size: 10 }
  );
  const [sorting, setSorting] = useState<
    Pick<RecordsRequest, "sort_by" | "sort_order">
  >(saved?.sorting ?? { sort_by: "started_at", sort_order: "desc" });
  const [chosenRow, setSelected] = useState<TrajectoryRecord | null>();
  const [investigation, investigate] = useState<{
    scope: string;
    origin: StepSearchOrigin;
  }>();
  const [cleaning, setCleaning] = useState(false);
  const [scheduling, setScheduling] = useState(false);

  const select = (row: TrajectoryRecord | null) => {
    setReply(undefined);
    setSelected(row);
  };
  const request: RecordsRequest = {
    include_replies: true,
    include_legacy_feedback: true,
    view: "conversation",
    ...filters,
    ...paging,
    ...sorting,
  };
  const records = useTrajectoryRecords(scope, request);
  // An explicit selection or dismissal takes precedence over the original chat link.
  const linkedRow =
    linkedReply && chosenRow === undefined
      ? records.data?.items.find(
          (row) => row.conversation_id === linkedReply.id
        )
      : undefined;
  const linkedSource = linkedRow?.matched_replies?.find(
    ({ source }) =>
      String(source.conversation_id) === linkedReply?.id &&
      source.assistant_message_id === linkedReply.message &&
      source.reply_revision === linkedReply.revision
  )?.source;
  const selected = linkedSource ? linkedRow : chosenRow;
  const reply = linkedSource ?? chosenReply;
  const onSearch =
    selected?.tenant_id === user.tenantId
      ? (origin: StepSearchOrigin) => investigate({ scope, origin })
      : undefined;
  useLayoutEffect(() => {
    if (!saved || restored.current || !records.data || !panel.current) return;
    const main = panel.current;
    const id = requestAnimationFrame(() => {
      main.scrollTop = saved.scrollTop;
      const content = main.querySelector(".ant-table-content");
      if (content) content.scrollLeft = saved.scrollLeft;
      restored.current = true;
    });
    return () => cancelAnimationFrame(id);
  }, [saved, records.data]);
  const expandedKeys =
    expanded ??
    (params.get("replies") === "1"
      ? (records.data?.items || [])
          .filter(
            (r) => r.matched_replies?.length || r.independent_executions?.length
          )
          .slice(0, 2)
          .map(recordKey)
      : []);
  const expandableKeys = (records.data?.items ?? [])
    .filter(
      (row) => row.matched_replies?.length || row.independent_executions?.length
    )
    .map(recordKey);
  const allOpen = expandableKeys.every((key) => expandedKeys.includes(key));
  const remember = (
    chosen: TrajectoryListState["chosen"]
  ): TrajectoryListState => ({
    scope,
    filters,
    paging,
    sorting,
    expanded: expandedKeys,
    roundPages,
    chosen,
    search,
    directoryLabels,
    advancedOpen,
    scrollTop: panel.current?.scrollTop ?? 0,
    scrollLeft:
      panel.current?.querySelector(".ant-table-content")?.scrollLeft ?? 0,
  });
  const selection = useReplySelection(request, records.data, remember);
  const toggleExpand = (row: TrajectoryRecord) => {
    const id = recordKey(row);
    setExpanded(
      expandedKeys.includes(id)
        ? expandedKeys.filter((k) => k !== id)
        : [...expandedKeys, id]
    );
  };
  const change = (next: TrajectoryFilters) => {
    if (diagnosis?.origin) diagnosis.edit({ origin: undefined });
    setExpanded([]);
    setRoundPages({});
    selection.clear();
    setFilters(next);
    setPaging((value) => ({ ...value, page: 1 }));
    select(null);
  };
  const directoryChange = (field: DirectoryField, option?: DirectoryOption) => {
    let next = resetFilters(filters, field, option?.id);
    const directoryFields: DirectoryField[] = [
      "tenant_id",
      "target_user_id",
      "agent_id",
      "conversation_id",
    ];
    const fieldIndex = directoryFields.indexOf(field);
    setDirectoryLabels((previous) => {
      const labels = { ...previous };
      for (const dependent of directoryFields.slice(fieldIndex))
        delete labels[dependent];
      if (option)
        labels[field] =
          option.name && option.name !== option.id
            ? option.name
            : t("trajectory.unnamedOption");
      return labels;
    });
    // Cross-tenant IDs need the tenant returned by the authorized facet.
    if (option && field !== "tenant_id" && !filters.tenant_id)
      next = { ...next, tenant_id: option.tenant_id };
    setSearch(
      field === "conversation_id" && option ? option.name || option.id : ""
    );
    change(next);
    if (field === "tenant_id") {
      setCleaning(false);
      setScheduling(false);
    }
  };
  const submitConversation = (text: string) => {
    const keyword = text.trim() || undefined;
    setSearch(text);
    if (
      !filters.conversation_id &&
      !filters.id_query &&
      keyword === filters.conversation_query
    )
      return;
    setDirectoryLabels((previous) => ({
      ...previous,
      conversation_id: undefined,
    }));
    change({
      ...filters,
      conversation_id: undefined,
      id_query: undefined,
      conversation_query: keyword,
    });
  };
  const clear = () => {
    setSearch("");
    setDirectoryLabels({});
    change(initial());
    setCleaning(false);
    setScheduling(false);
  };
  const refresh = () => {
    select(null);
    setPaging((value) => ({ ...value, page: 1 }));
    records.refresh();
  };
  const tenant = filters.tenant_id;
  const canCleanup = isSuperAdmin || (!!tenant && tenant === user.tenantId);
  const sortOrder = (field: RecordsRequest["sort_by"]) =>
    sorting.sort_by === field
      ? sorting.sort_order === "asc"
        ? ("ascend" as const)
        : ("descend" as const)
      : null;
  const statusOptions: { text: string; value: TrajectoryFilterStatus }[] = [
    { text: t("trajectory.success"), value: "success" },
    { text: t("trajectory.error"), value: "error" },
    { text: t("trajectory.businessStatus.cancelled"), value: "cancelled" },
    {
      text: t("trajectory.availability.not_captured"),
      value: "not_captured",
    },
    { text: t("trajectory.availability.expired"), value: "expired" },
    { text: t("trajectory.availability.unarchived"), value: "unarchived" },
  ];
  const modelHeader = (
    <div className="flex items-center justify-between gap-1">
      {t("trajectory.models")}
      <Popover
        trigger="click"
        content={
          <DirectoryFilter
            key={tenant || "all"}
            facet="models"
            filters={{ tenant_id: tenant }}
            value={filters.model}
            onChange={(models) =>
              change({ ...filters, model: models.length ? models : undefined })
            }
          />
        }
      >
        <button
          aria-label={t("trajectory.filterModels")}
          className={filters.model ? "text-blue-600" : "text-gray-400"}
        >
          <Filter size={13} />
        </button>
      </Popover>
    </div>
  );
  const columns: ColumnsType<TrajectoryRecord> = [
    {
      title: t("trajectory.agentSession"),
      dataIndex: "root_agent_name",
      width: 250,
      render: (_, row) => (
        <div className="trajectory-record-agent">
          <button className="trajectory-link" onClick={() => select(row)}>
            {(row.root_agent_name && row.root_agent_name !== row.root_agent_id
              ? row.root_agent_name
              : null) || t("trajectory.unknownAgent")}
            {row.root_agent_deleted ? t("common.deletedAgentSuffix") : ""}
            <ChevronRight size={13} />
          </button>
          <span
            title={`${row.conversation_title || ""} · ${row.conversation_id}`}
          >
            {row.conversation_title || row.conversation_id}
          </span>
        </div>
      ),
    },
    {
      title: t("trajectory.latestVersion"),
      key: "root_agent_version_no",
      width: 126,
      render: (_, row) => (
        <span
          className={`trajectory-version-tag${row.root_agent_version_no === 0 ? " is-draft" : ""}`}
        >
          <AgentVersion
            version={row.root_agent_version_no}
            name={row.root_agent_version_name}
          />
        </span>
      ),
    },
    {
      title: t("trajectory.rounds"),
      key: "round_count",
      width: 110,
      render: (_, row) => (
        <div className="trajectory-conversation-count">
          <span>
            {formatMetric(row.round_count, 0)} {t("trajectory.roundUnit")}
          </span>
          {(!!row.matched_replies?.length ||
            !!row.independent_executions?.length) && (
            <button
              className="trajectory-link"
              aria-expanded={expandedKeys.includes(recordKey(row))}
              onClick={(ev) => {
                ev.stopPropagation();
                toggleExpand(row);
              }}
            >
              {selection.filtered && row.matched_replies?.length
                ? t("evolution.matches", { count: row.matched_replies.length })
                : t(
                    expandedKeys.includes(recordKey(row))
                      ? "evolution.collapseSources"
                      : "evolution.expandSources"
                  )}
            </button>
          )}
        </div>
      ),
    },
    {
      title: t("trajectory.status"),
      key: "status",
      width: 110,
      filteredValue: filters.status ?? null,
      filters: statusOptions,
      filterMultiple: true,
      render: (_, row) => (
        <div>
          <TrajectoryStatus status={row.status || row.availability} />
        </div>
      ),
    },
    {
      title: modelHeader,
      key: "models",
      width: 160,
      render: (_, row) => (
        <span className="trajectory-record-model">
          {row.models.join(", ") || "—"}
        </span>
      ),
    },
    {
      title: t("trajectory.cumulativeDuration"),
      key: "duration_ms",
      width: 100,
      sorter: true,
      sortOrder: sortOrder("duration_ms"),
      render: (_, row) =>
        `${formatMetric(row.duration_ms == null ? null : row.duration_ms / 1000)} s`,
    },
    {
      title: t("trajectory.totalTokens"),
      key: "total_tokens",
      width: 110,
      sorter: true,
      sortOrder: sortOrder("total_tokens"),
      render: (_, row) => (
        <>
          {formatMetric(row.usage?.total, 0)}
          {row.usage && !row.usage.complete && (
            <small className="block text-amber-700">
              {t("trajectory.partial")}
            </small>
          )}
        </>
      ),
    },
    {
      title: t("trajectory.users"),
      width: 100,
      render: (_, row) => row.user_name || row.user_id,
    },
    {
      title: (
        <div className="flex items-center gap-1">
          {t("trajectory.lastExecution")}
          <div
            onClick={(event) => event.stopPropagation()}
            onKeyDown={(event) => event.stopPropagation()}
          >
            <Popover
              trigger="click"
              content={
                <div className="flex flex-col gap-3">
                  <DatePicker.RangePicker
                    showTime
                    allowEmpty={[true, true]}
                    value={[
                      filters.started_from
                        ? dayjs(filters.started_from).tz("Asia/Shanghai")
                        : null,
                      filters.started_to
                        ? dayjs(filters.started_to).tz("Asia/Shanghai")
                        : null,
                    ]}
                    onChange={(values) =>
                      change({
                        ...filters,
                        started_from: values?.[0]
                          ? dayjs
                              .tz(
                                values[0].format("YYYY-MM-DD HH:mm:ss"),
                                "Asia/Shanghai"
                              )
                              .toISOString()
                          : undefined,
                        started_to: values?.[1]
                          ? dayjs
                              .tz(
                                values[1].format("YYYY-MM-DD HH:mm:ss"),
                                "Asia/Shanghai"
                              )
                              .toISOString()
                          : undefined,
                      })
                    }
                  />
                  <Button
                    onClick={() =>
                      change({
                        ...filters,
                        started_from: undefined,
                        started_to: undefined,
                      })
                    }
                  >
                    {t("trajectory.clear")}
                  </Button>
                </div>
              }
            >
              <button
                aria-label={t("trajectory.filterTime")}
                className={
                  filters.started_from || filters.started_to
                    ? "text-blue-600"
                    : "text-gray-400"
                }
              >
                <Filter size={13} />
              </button>
            </Popover>
          </div>
        </div>
      ),
      key: "started_at",
      width: 180,
      sorter: true,
      sortDirections: ["ascend", "descend", "ascend"],
      sortOrder: sortOrder("started_at"),
      render: (_, row) => formatTraceTime(row.started_at),
    },
    {
      title: t("trajectory.conversationId"),
      width: 300,
      render: (_, row) => <code>{row.conversation_id}</code>,
    },
  ];
  if (isSuperAdmin)
    columns.splice(8, 0, {
      title: t("trajectory.tenants"),
      width: 150,
      render: (_, row) =>
        row.tenant_name && row.tenant_name !== row.tenant_id
          ? row.tenant_name
          : "—",
    });
  return (
    <main className="trajectory-center" ref={panel}>
      <header className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold">{t("trajectory.title")}</h1>
          <p className="mt-1 text-xs leading-[18px] text-gray-500">
            {t("trajectory.subtitle")}
          </p>
        </div>
        <div className="trajectory-page-actions">
          <Link
            href={`/${i18n?.language?.startsWith("en") ? "en" : "zh"}/observability/imports`}
          >
            <Button>{t("trajectory.importedList")}</Button>
          </Link>
          <Tooltip title={canCleanup ? "" : t("trajectory.cleanupContext")}>
            <span>
              <Dropdown
                trigger={["click"]}
                menu={{
                  items: [
                    {
                      key: "manual",
                      label: t("trajectory.manualCleanup"),
                      icon: <Trash2 size={14} />,
                      disabled: !canCleanup,
                      title: canCleanup
                        ? undefined
                        : t("trajectory.cleanupContext"),
                    },
                    {
                      key: "schedule",
                      label: t("trajectory.scheduledCleanup"),
                      icon: <Clock3 size={14} />,
                      disabled: !isSuperAdmin && !tenant,
                      title:
                        isSuperAdmin || tenant
                          ? undefined
                          : t("trajectory.scheduleSelectTenant"),
                    },
                  ],
                  onClick: ({ key }) => {
                    if (key === "manual" && canCleanup) setCleaning(true);
                    if (key === "schedule" && (isSuperAdmin || tenant))
                      setScheduling(true);
                  },
                }}
              >
                <Button icon={<Trash2 size={14} />} disabled={!canCleanup}>
                  {t("trajectory.cleanup")}
                  <ChevronDown size={14} />
                </Button>
              </Dropdown>
            </span>
          </Tooltip>
        </div>
      </header>
      <TrajectoryFilterBar
        filters={filters}
        isSuperAdmin={isSuperAdmin}
        labels={directoryLabels}
        versions={records.data?.agent_version_options ?? []}
        statusOptions={statusOptions}
        search={search}
        onEdit={setSearch}
        onSubmit={submitConversation}
        open={advancedOpen}
        onToggle={() => setAdvancedOpen((current) => !current)}
        onDirectory={directoryChange}
        onChange={change}
        onClear={clear}
      />
      <TrajectorySummary
        summary={records.data?.summary}
        pending={records.isPending}
      />
      {records.isError && (
        <TrajectoryError error={records.error} retry={refresh} />
      )}
      <section className="trajectory-table-panel min-h-0 flex-1">
        <div
          role="toolbar"
          aria-label={t("trajectory.recordList")}
          className="mb-3 flex flex-wrap items-center gap-3"
        >
          <div className="flex items-center gap-2">
            <h2 className="text-sm font-medium">
              {t("trajectory.recordList")}
            </h2>
            {records.progress && (
              <span
                role="status"
                className="text-xs text-[var(--color-text-secondary)]"
              >
                {t("trajectory.loadingRecords", { ...records.progress })}
              </span>
            )}
            {records.data && (
              <span className="text-xs text-[var(--color-text-secondary)]">
                {t("trajectory.recordTotal", { count: records.data.total })}
              </span>
            )}
            {expandableKeys.length > 0 && (
              <Button
                type="link"
                size="small"
                aria-expanded={allOpen}
                onClick={() =>
                  setExpanded(
                    allOpen
                      ? expandedKeys.filter(
                          (key) => !expandableKeys.includes(key)
                        )
                      : Array.from(
                          new Set([...expandedKeys, ...expandableKeys])
                        )
                  )
                }
              >
                {t(allOpen ? "trajectory.collapseAll" : "trajectory.expandAll")}
              </Button>
            )}
          </div>
          <div className="ml-auto flex flex-wrap items-center justify-end gap-2">
            {selection.toolbar}
            <Button
              icon={<RefreshCw size={14} />}
              loading={records.isFetching}
              disabled={records.isFetching}
              onClick={refresh}
            >
              {t("trajectory.refreshData")}
            </Button>
          </div>
        </div>
        <Table<TrajectoryRecord>
          className="trajectory-table [&_.ant-table-tbody>tr.ant-table-measure-row>td]:!h-0 [&_.ant-table-tbody>tr.ant-table-measure-row>td]:!border-0"
          size="middle"
          rowKey={recordKey}
          columns={[selection.column, ...columns]}
          expandable={{
            expandedRowKeys: expandedKeys,
            showExpandColumn: false,
            rowExpandable: (r) =>
              !!r.matched_replies?.length || !!r.independent_executions?.length,
            expandedRowRender: (row, _index, _indent, expanded) =>
              expanded &&
              selection.renderRows(
                row,
                (source) => {
                  setReply(source);
                  setSelected(row);
                },
                roundPages[recordKey(row)] ?? 1,
                (page) =>
                  setRoundPages((previous) => ({
                    ...previous,
                    [recordKey(row)]: page,
                  }))
              ),
          }}
          dataSource={records.data?.items ?? []}
          loading={records.isFetching}
          pagination={false}
          scroll={{ x: isSuperAdmin ? 1776 : 1626 }}
          locale={{
            emptyText: records.isError
              ? t("trajectory.queryFailed")
              : t("trajectory.empty"),
          }}
          onRow={(row) => ({
            onClick: () => select(row),
            className: "cursor-pointer",
            tabIndex: 0,
            onKeyDown: (event) => {
              if (event.key === "Enter" && event.target === event.currentTarget)
                select(row);
            },
          })}
          onChange={(_pagination, tableFilters, sorter, extra) => {
            if (extra.action === "filter") {
              const status = statusOptions
                .filter(({ value }) => tableFilters.status?.includes(value))
                .map(({ value }) => value);
              change({
                ...filters,
                status: status.length ? status : undefined,
              });
            }
            if (extra.action === "sort" && !Array.isArray(sorter)) {
              setSorting({
                sort_by: sorter.order
                  ? (sorter.columnKey as RecordsRequest["sort_by"])
                  : "started_at",
                sort_order: sorter.order === "ascend" ? "asc" : "desc",
              });
              setPaging((previous) => ({ ...previous, page: 1 }));
            }
          }}
        />
        <div className="mt-4 flex justify-end">
          <Pagination
            current={paging.page}
            pageSize={paging.page_size}
            total={records.data?.total ?? 0}
            showSizeChanger
            pageSizeOptions={[5, 10, 20]}
            onChange={(page, page_size) =>
              setPaging({
                page: page_size === paging.page_size ? page : 1,
                page_size,
              })
            }
          />
        </div>
      </section>
      {selected && reply && "trajectory_id" in reply ? (
        <ExecutionDrawer
          reference={reply}
          onSearch={onSearch}
          row={selected}
          onClose={() => select(null)}
        />
      ) : (
        selected && (
          <TrajectoryDrawer
            focusSource={
              reply && "assistant_message_id" in reply ? reply : undefined
            }
            key={recordKey(selected)}
            onSearch={onSearch}
            row={selected}
            onReset={refresh}
            onClose={() => setSelected(null)}
          />
        )
      )}
      {investigation?.scope === scope && onSearch && (
        <StepSearchDrawer
          key={scope}
          origin={investigation.origin}
          remember={remember}
          onClose={() => investigate(undefined)}
        />
      )}
      {cleaning && canCleanup && (
        <CleanupDialog
          key={scope}
          selectTenant={isSuperAdmin}
          tenantId={isSuperAdmin ? undefined : user.tenantId}
          onClose={() => setCleaning(false)}
          onComplete={refresh}
        />
      )}
      {scheduling && (isSuperAdmin || tenant) && (
        <CleanupScheduleDialog
          key={isSuperAdmin ? "all" : tenant}
          scope={scope}
          tenantId={isSuperAdmin ? undefined : tenant}
          allTenants={isSuperAdmin}
          onClose={() => setScheduling(false)}
        />
      )}
    </main>
  );
}
