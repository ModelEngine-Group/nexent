// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import {
  createElement,
  useId,
  useState,
  type HTMLAttributes,
  type ReactNode,
} from "react";
import { Avatar } from "antd";
import { Clock } from "lucide-react";
import { useTranslation } from "react-i18next";
import { cn } from "@/lib/utils";
import {
  getAgentIcon,
  getAgentUploadedIconRevision,
} from "@/lib/chat/agentIconUtils";
import type { TagAssignmentValue } from "@/types/tagManagement";
import { API_ENDPOINTS } from "@/services/api";
import { formatDate } from "@/lib/date";
import type { Agent } from "@/types/agentConfig";
import type { AgentCardItem } from "./types";
import { CheckMark } from "./ResourceDrawer";
import { ResourceAssignedTags } from "./ResourceAssignedTags";
import styles from "./ResourcePickerDrawer.module.css";

export function toLocalCard(
  agent: Pick<
    Agent,
    | "id"
    | "name"
    | "display_name"
    | "description"
    | "icon_url"
    | "update_time"
    | "create_time"
    | "version_name"
    | "version_label"
    | "current_version_no"
    | "tags"
  >
): AgentCardItem {
  const updatedAt =
    agent.update_time || agent.create_time
      ? formatDate(agent.update_time ?? agent.create_time)
      : undefined;
  return {
    id: String(agent.id),
    agentId: Number(agent.id),
    tagResourceId: String(agent.id),
    iconUrl:
      agent.icon_url?.trim() && Number(agent.id) > 0
        ? API_ENDPOINTS.agent.icon(
            Number(agent.id),
            getAgentUploadedIconRevision(agent.icon_url)
          )
        : undefined,
    name: agent.display_name || agent.name,
    description: agent.description ?? "",
    updatedAt,
    version:
      agent.version_name?.trim() ||
      agent.version_label?.trim() ||
      (agent.current_version_no != null
        ? String(agent.current_version_no)
        : undefined),
    tags: agent.tags ?? [],
  };
}

export function AgentSelectionCard({
  item,
  selected,
  onToggle,
  icon,
  disabled = false,
  refreshKey,
  assignments,
  disabledReason,
  versionDetails,
  actions,
  compact = false,
}: {
  item: AgentCardItem;
  selected: boolean;
  onToggle: () => void;
  icon: ReactNode;
  disabled?: boolean;
  refreshKey?: number;
  assignments?: TagAssignmentValue[];
  disabledReason?: string;
  versionDetails?: ReactNode;
  actions?: ReactNode;
  compact?: boolean;
}) {
  const { t } = useTranslation("common");
  const reasonId = useId();
  const [failedIconSource, setFailedIconSource] = useState<string>();
  const iconSource =
    failedIconSource === item.iconUrl ? undefined : item.iconUrl;
  const agentId = item.agentId ?? Number(item.id);
  const fallbackIcon =
    Number.isInteger(agentId) && agentId >= 0
      ? createElement(getAgentIcon({ agent_id: agentId }), {
          size: 20,
          "aria-hidden": true,
        })
      : icon;
  const tags = item.tagResourceId ? (
    <ResourceAssignedTags
      resourceType="agent"
      resourceId={item.tagResourceId}
      tags={item.tags}
      refreshKey={refreshKey}
      assignments={assignments}
    />
  ) : (
    item.tags?.map((tag) => (
      <span
        key={tag}
        className="rounded bg-muted px-1.5 text-xs text-muted-foreground"
      >
        {tag}
      </span>
    ))
  );
  return (
    <div
      data-resource-agent-card
      role="option"
      aria-label={item.name}
      aria-selected={selected}
      aria-disabled={disabled}
      aria-describedby={disabledReason ? reasonId : undefined}
      tabIndex={disabled ? -1 : 0}
      onClick={() => {
        if (!disabled) onToggle();
      }}
      onKeyDown={(event) => {
        if (
          !disabled &&
          event.target === event.currentTarget &&
          (event.key === "Enter" || event.key === " ")
        ) {
          event.preventDefault();
          onToggle();
        }
      }}
      className={cn(
        styles.agentCard,
        compact ? styles.agentCardCompact : "bg-white",
        !disabled &&
          "cursor-pointer focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary",
        !compact && !disabled && "hover:!shadow-[inset_0_0_0_1px_#0067d1]",
        disabled && "cursor-not-allowed opacity-50"
      )}
    >
      <div
        className={cn("absolute", compact ? "right-4 top-4" : "right-6 top-7")}
        onClick={(event) => event.stopPropagation()}
      >
        <CheckMark
          checked={selected}
          disabled={disabled}
          onToggle={onToggle}
          ariaLabel={item.name}
        />
      </div>
      <div className="flex min-h-10 shrink-0 items-start gap-3 pr-6">
        <Avatar
          shape="square"
          size={compact ? 48 : 40}
          src={iconSource}
          onError={() => {
            setFailedIconSource(item.iconUrl);
            return false;
          }}
          icon={fallbackIcon}
          className={cn(
            "shrink-0 !rounded-[8px]",
            iconSource ? "!bg-white" : "!bg-primary/10 !text-primary"
          )}
        />
        <div className="flex min-w-0 flex-1 flex-col gap-1">
          <span
            className={cn(
              "min-w-0 truncate font-medium text-[#191919]",
              compact ? "text-sm leading-5" : "text-[16px] leading-[24px]"
            )}
          >
            {item.name}
          </span>
          {versionDetails ??
            (item.version && (
              <span
                className={styles.agentVersion}
                title={`${t("agent.version")}: ${item.version}`}
              >
                {t("agent.version")}: {item.version}
              </span>
            ))}
        </div>
      </div>
      <p className="line-clamp-2 h-[42px] shrink-0 text-[12px] font-normal leading-[20px] text-[#777777]">
        {item.description}
      </p>
      {!compact && (
        <div className="flex flex-wrap items-center gap-1">{tags}</div>
      )}
      {disabledReason && (
        <p id={reasonId} className="text-xs text-destructive">
          {disabledReason}
        </p>
      )}
      <div
        className={
          compact
            ? "mt-auto flex min-h-5 items-center gap-2"
            : styles.agentMetadata
        }
      >
        {compact && (
          <div className="flex min-w-0 flex-wrap items-center gap-1">
            {tags}
          </div>
        )}
        {!compact && item.updatedAt && (
          <span className={styles.agentUpdatedAt}>
            <Clock size={14} className="shrink-0" />
            {t("agentConfig.list.updatedAt", { date: item.updatedAt })}
          </span>
        )}
        {actions && (
          <div
            className={cn("ml-auto", compact && "shrink-0")}
            onClick={(event) => event.stopPropagation()}
          >
            {actions}
          </div>
        )}
      </div>
    </div>
  );
}

export function AgentSelectionGrid({
  className,
  ...props
}: HTMLAttributes<HTMLDivElement>) {
  return (
    <div
      role="listbox"
      aria-multiselectable="true"
      {...props}
      className={cn(styles.agentGrid, className)}
    />
  );
}
