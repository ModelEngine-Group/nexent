// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import { createElement, useState, type FC } from "react";
import { Dropdown, Pagination, Tooltip, message } from "antd";
import type { MenuProps } from "antd";
import { ChevronDown } from "lucide-react";
import {
  publishedAgentForChatOptions,
  useAgentDiscovery,
} from "@/hooks/agent/useAgentDiscovery";
import { useAuthorizationContext } from "@/components/providers/AuthorizationProvider";
import { useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { getAgentIcon } from "@/lib/chat/agentIconUtils";
import type { Agent } from "@/types/agentConfig";
import { readSessionRecentAgentIds } from "./recent-agent-ids";

export interface AgentSelectorDropdownProps {
  selectedAgent?: Agent | null;
  onAgentSelected: (agent: Agent) => void;
}

export const AgentSelectorDropdown: FC<AgentSelectorDropdownProps> = ({
  selectedAgent,
  onAgentSelected,
}) => {
  const { t } = useTranslation();
  const { user } = useAuthorizationContext();
  const identity = JSON.stringify([user?.tenantId, user?.id]);
  const queryClient = useQueryClient();
  const [open, setOpen] = useState(false);
  const [page, setPage] = useState(1);
  const [recentIds, setRecentIds] = useState<number[]>([]);
  const pageSize = 12;
  const { data, isError, isLoading, refetch } = useAgentDiscovery(
    { tab: "recent", page, pageSize, agentIds: recentIds },
    open && Boolean(selectedAgent)
  );

  if (!selectedAgent) return null;

  const menuItems: MenuProps["items"] = data?.items.map((agent) => {
    const Icon = getAgentIcon(agent);
    return {
      key: String(agent.agent_id),
      icon: <Icon className="size-4 text-primary" aria-hidden />,
      label: agent.display_name || agent.name,
    };
  });

  const handleMenuClick: MenuProps["onClick"] = async ({ key }) => {
    setOpen(false);
    try {
      const agent = await queryClient.fetchQuery(
        publishedAgentForChatOptions(identity, Number(key))
      );
      if (agent) {
        onAgentSelected(agent);
        return;
      }
    } catch {
      // The same message covers an Agent removed since the menu was opened.
    }
    message.error(t("chatInterface.errorFetchingConversationDetailsError"));
  };

  const agentName = selectedAgent.display_name || selectedAgent.name;
  const AgentIcon = getAgentIcon(selectedAgent);

  return (
    <Dropdown
      menu={{ items: menuItems, onClick: handleMenuClick }}
      trigger={["click"]}
      open={open}
      onOpenChange={(next) => {
        if (next) {
          setPage(1);
          setRecentIds(readSessionRecentAgentIds());
        }
        setOpen(next);
      }}
      popupRender={(menu) => (
        <div className="rounded-md bg-background shadow-md">
          {isLoading && (
            <p className="p-2" role="status">
              {t("chat.chat.loadingAgents")}
            </p>
          )}
          {isError && (
            <button
              className="p-2"
              type="button"
              onClick={() => void refetch()}
            >
              {t("chat.threadList.retry")}
            </button>
          )}
          {menu}
          {data && data.total > pageSize && (
            <Pagination
              className="p-2"
              simple
              size="small"
              current={page}
              pageSize={pageSize}
              total={data.total}
              onChange={setPage}
            />
          )}
        </div>
      )}
    >
      <button
        type="button"
        className="flex w-full cursor-pointer items-center gap-1.5 rounded-[4px] py-1 pl-0.5 pr-2 text-[14px] font-medium leading-5 text-[#191919] hover:bg-accent"
      >
        <span className="grid size-6 shrink-0 place-items-center rounded-md border border-[#d9d9d9] bg-white">
          {createElement(AgentIcon, {
            className: "size-3.5 text-primary",
            "aria-hidden": true,
          })}
        </span>
        <Tooltip title={agentName}>
          <span className="min-w-0 flex-1 truncate text-left">{agentName}</span>
        </Tooltip>
        <ChevronDown className="size-4 shrink-0 text-[#808080]" aria-hidden />
      </button>
    </Dropdown>
  );
};
