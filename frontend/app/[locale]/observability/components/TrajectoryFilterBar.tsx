// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { useId, type ReactNode } from "react";
import { Button, Tag } from "antd";
import dayjs from "dayjs";
import { ChevronDown, SlidersHorizontal } from "lucide-react";
import { useTranslation } from "react-i18next";
import type {
  DirectoryField,
  DirectoryOption,
  TrajectoryFilterStatus,
  TrajectoryFilters,
  TrajectoryListState,
} from "@/types/trajectory";
import { AgentVersion } from "./AgentVersion";
import { DirectoryFilter, ConversationSearch } from "./DirectoryFilter";
import { ReplyFilters } from "./ReplySelection";

interface FilterBarProps {
  filters: TrajectoryFilters;
  isSuperAdmin: boolean;
  labels: TrajectoryListState["directoryLabels"];
  versions: number[];
  statusOptions: { text: string; value: TrajectoryFilterStatus }[];
  search: string;
  onEdit: (text: string) => void;
  onSubmit: (text: string) => void;
  open: boolean;
  onToggle: () => void;
  onDirectory: (field: DirectoryField, option?: DirectoryOption) => void;
  onChange: (next: TrajectoryFilters) => void;
  onClear: () => void;
}

export function TrajectoryFilterBar({
  filters,
  isSuperAdmin,
  labels,
  versions,
  statusOptions,
  search,
  onEdit,
  onSubmit,
  open,
  onToggle,
  onDirectory,
  onChange,
  onClear,
}: FilterBarProps) {
  const { t } = useTranslation();
  const advancedId = useId();
  const { tenant_id, target_user_id, agent_id } = filters;
  const chips: ReactNode[] = [];
  const advanced = new Set<string>();

  function add(
    key: keyof TrajectoryFilters,
    label: string,
    content: ReactNode,
    remove: () => void,
    group?: string
  ) {
    if (group) advanced.add(group);
    chips.push(
      <Tag
        key={key === "model" || key === "status" ? key + ":" + content : key}
        closable
        onClose={remove}
      >
        {label}: {content}
      </Tag>
    );
  }

  const directoryFields: DirectoryField[] = [
    "tenant_id",
    "target_user_id",
    "agent_id",
    "conversation_id",
  ];
  for (const field of directoryFields) {
    const id = filters[field];
    if (!id || (field === "tenant_id" && !isSuperAdmin)) continue;
    const value = labels[field] || id;
    add(
      field,
      t("trajectory.filterLabels." + field),
      field === "conversation_id" && value !== id ? value + " · " + id : value,
      () => onDirectory(field),
      field === "tenant_id" ? field : undefined
    );
  }
  if (filters.conversation_query) {
    add(
      "conversation_query",
      t("trajectory.filterLabels.conversation_query"),
      filters.conversation_query,
      () => onSubmit("")
    );
  }
  for (const field of ["model", "status"] as const) {
    for (const value of filters[field] ?? []) {
      const label =
        field === "status"
          ? statusOptions.find((option) => option.value === value)?.text
          : value;
      add(field, t("trajectory.filterLabels." + field), label ?? value, () => {
        const remaining = filters[field]?.filter((item) => item !== value);
        onChange({
          ...filters,
          [field]: remaining?.length ? remaining : undefined,
        });
      });
    }
  }
  const remove = (key: keyof TrajectoryFilters) => () =>
    onChange({ ...filters, [key]: undefined });
  if (filters.agent_version_no != null) {
    add(
      "agent_version_no",
      t("evolution.executionVersion"),
      <AgentVersion version={filters.agent_version_no} />,
      remove("agent_version_no"),
      "agent_version_no"
    );
  }
  if (filters.reply_status) {
    add(
      "reply_status",
      t("evolution.replyStatus"),
      t("trajectory.availability." + filters.reply_status),
      remove("reply_status"),
      "reply_status"
    );
  }
  if (filters.opinion) {
    add(
      "opinion",
      t("evolution.opinion"),
      t(
        "evolution." +
          (filters.opinion === "none" ? "noneFeedback" : filters.opinion)
      ),
      remove("opinion"),
      "opinion"
    );
  }
  if (filters.has_comment != null) {
    add(
      "has_comment",
      t("evolution.comment"),
      t(filters.has_comment ? "evolution.hasComment" : "evolution.noComment"),
      remove("has_comment"),
      "has_comment"
    );
  }
  for (const field of [
    "started_from",
    "started_to",
    "reply_started_from",
    "reply_started_to",
  ] as const) {
    const date = filters[field];
    if (!date) continue;
    const reply = field.startsWith("reply_");
    const label = reply
      ? t(
          field === "reply_started_from"
            ? "evolution.replyFrom"
            : "evolution.replyTo"
        )
      : t("trajectory.filterLabels." + field);
    add(
      field,
      label,
      (reply ? dayjs(date) : dayjs(date).tz("Asia/Shanghai")).format(
        "YYYY-MM-DD HH:mm:ss"
      ),
      remove(field),
      reply ? "replyTime" : undefined
    );
  }

  return (
    <section
      className="trajectory-panel trajectory-filters"
      data-role={isSuperAdmin ? "SU" : "OPS"}
    >
      <div className="trajectory-filter-main">
        <DirectoryFilter
          key={JSON.stringify(["users", tenant_id])}
          facet="users"
          filters={{ tenant_id }}
          value={target_user_id}
          selectedLabel={labels.target_user_id}
          onChange={(option) => onDirectory("target_user_id", option)}
        />
        <DirectoryFilter
          key={JSON.stringify(["agents", tenant_id, target_user_id])}
          facet="agents"
          filters={{ tenant_id, target_user_id }}
          value={agent_id}
          selectedLabel={labels.agent_id}
          onChange={(option) => onDirectory("agent_id", option)}
        />
        <ConversationSearch
          key={JSON.stringify([tenant_id, target_user_id, agent_id])}
          filters={filters}
          value={search}
          onEdit={onEdit}
          onSubmit={onSubmit}
          onChoose={(option) => onDirectory("conversation_id", option)}
        />
        <Button
          aria-expanded={open}
          aria-controls={advancedId}
          onClick={onToggle}
          className="trajectory-filter-toggle"
          icon={<SlidersHorizontal size={15} />}
        >
          {t(open ? "trajectory.lessFilters" : "trajectory.moreFilters")}
          {advanced.size > 0 && (
            <span className="trajectory-filter-count">{advanced.size}</span>
          )}
          <ChevronDown size={14} className={open ? "rotate-180" : undefined} />
        </Button>
      </div>
      <div
        id={advancedId}
        className="trajectory-filter-advanced"
        hidden={!open}
      >
        {isSuperAdmin && (
          <DirectoryFilter
            facet="tenants"
            filters={{}}
            value={tenant_id}
            selectedLabel={labels.tenant_id}
            onChange={(option) => onDirectory("tenant_id", option)}
          />
        )}
        <ReplyFilters value={filters} versions={versions} change={onChange} />
      </div>
      {chips.length > 0 && (
        <div className="trajectory-active-filters">
          <span className="text-[var(--color-text-secondary)]">
            {t("trajectory.activeFilters")}
          </span>
          {chips}
          <Button size="small" type="link" onClick={onClear}>
            {t("trajectory.clear")}
          </Button>
        </div>
      )}
    </section>
  );
}
