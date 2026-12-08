// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  useParams,
  usePathname,
  useRouter,
  useSearchParams,
} from "next/navigation";
import { Button, ConfigProvider, Result, Spin, Tabs } from "antd";
import antdEnUs from "antd/locale/en_US";
import antdZhCn from "antd/locale/zh_CN";
import { Bot, Puzzle, ShieldCheck, Sparkles } from "lucide-react";
import { useTranslation } from "react-i18next";
import { RepositoryPresentationContext } from "@/hooks/useRepositoryPresentation";
import { useQueryClient } from "@tanstack/react-query";
import { useAuthorizationContext } from "@/components/providers/AuthorizationProvider";
import {
  RESOURCE_REPOSITORY_PERMISSION_ROUTE,
  RESOURCE_REPOSITORY_TABS,
  REPOSITORY_DEPLOYMENT_FILTERS,
  REPOSITORY_OWNERSHIP_FILTERS,
} from "@/const/resourceRepository";
import {
  buildResourceRepositoryHref,
  parseResourceRepositoryTarget,
} from "@/lib/resourceRepositoryRoutes";
import type {
  ResourceRepositoryTarget,
  ResourceRepositoryView,
} from "@/types/resourceRepository";
import { AgentSpace } from "./agent-space";
import { SkillSpace } from "./skill-space";
import { MySkill } from "./my-skill";
import { McpSpace, useMcpSpaceController } from "./mcp-space";
import { MyMcp } from "./my-mcp";
import ResourceReviewCenter from "./components/ResourceReviewCenter";
import "./resource-space.css";

const quickFilterLabels = {
  all: "repository.mine.filter.all",
  created: "repository.mine.filter.created",
  others: "repository.mine.filter.others",
  remote_link: "mcpTools.deploymentType.remoteLink",
  container: "mcpTools.deploymentType.container",
  api: "mcpTools.deploymentType.api",
} as const;

function McpContent({
  view,
  sortByPublished,
}: {
  view: ResourceRepositoryView;
  sortByPublished: boolean;
}) {
  const controller = useMcpSpaceController(view, sortByPublished);
  return (
    <>
      {view === "mine" ? (
        <MyMcp {...controller.mineProps} />
      ) : (
        <McpSpace {...controller.repositoryProps} />
      )}
      {controller.dialogs}
    </>
  );
}

export default function ResourceRepositoryPage() {
  const { t, i18n } = useTranslation("common");
  const { locale } = useParams<{ locale: string }>();
  const router = useRouter();
  const pathname = usePathname();
  const params = useSearchParams();
  const pendingChanges = useRef<Record<string, string | null> | null>(null);
  const updateQuery = useCallback(
    (changes: Record<string, string | null>, replace = false) => {
      const scheduled = pendingChanges.current !== null;
      pendingChanges.current = { ...pendingChanges.current, ...changes };
      if (scheduled) return;
      queueMicrotask(() => {
        const current = new URL(window.location.href);
        const next = current.searchParams;
        const previous = next.toString();
        Object.entries(pendingChanges.current || {}).forEach(([key, value]) =>
          value === null ? next.delete(key) : next.set(key, value)
        );
        pendingChanges.current = null;
        const query = next.toString();
        if (query === previous) return;
        window.history[replace ? "replaceState" : "pushState"](
          null,
          "",
          `${pathname}${query ? `?${query}` : ""}${current.hash}`
        );
      });
    },
    [pathname]
  );
  const presentation = useMemo(
    () => ({
      layout:
        params.get("layout") === "list"
          ? ("list" as const)
          : ("cards" as const),
      resourceType: params.get("tab") || "agent",
      query: params,
      updateQuery,
    }),
    [params, updateQuery]
  );

  const { user, isAuthzReady, canAccessRoute } = useAuthorizationContext();
  const queryClient = useQueryClient();
  const identity = `${user?.id}:${user?.tenantId}:${user?.roles?.join(",") ?? user?.role}`;
  const [preparedIdentity, setPreparedIdentity] = useState<string | null>(null);
  useEffect(() => {
    queryClient.removeQueries({
      predicate: ({ queryKey }) =>
        /repository|myEditable|mcp|skills|resourceReview/i.test(
          String(queryKey[0])
        ),
    });
    // eslint-disable-next-line react-hooks/set-state-in-effect -- Mount children only after identity caches have been cleared.
    setPreparedIdentity(identity);
  }, [identity, queryClient]);
  if (!isAuthzReady || preparedIdentity !== identity)
    return (
      <div className="flex h-full items-center justify-center">
        <Spin />
      </div>
    );
  if (!canAccessRoute(RESOURCE_REPOSITORY_PERMISSION_ROUTE))
    return <Result status="403" title={t("resourceCenter.accessDenied")} />;
  const parsed = parseResourceRepositoryTarget(params);
  if (!parsed.valid)
    return <Result status="404" title={t("resourceCenter.invalidTarget")} />;
  const target = parsed.target;
  const view =
    target.tab === "agent" ? "repository" : (target.view ?? "repository");
  const showViewTabs = target.tab === "mcp" || target.tab === "skill";
  const filterKey = target.tab === "mcp" ? "deployment" : "ownership";
  const filterValues =
    target.tab === "mcp"
      ? REPOSITORY_DEPLOYMENT_FILTERS
      : REPOSITORY_OWNERSHIP_FILTERS;
  const activeFilter =
    filterValues.find((value) => value === params.get(filterKey)) ?? "all";
  const navigate = (next: ResourceRepositoryTarget) =>
    router.push(buildResourceRepositoryHref(locale || "en", next));
  const icons = {
    agent: <Bot size={16} />,
    mcp: <Puzzle size={16} />,
    skill: <Sparkles size={16} />,
    review: <ShieldCheck size={16} />,
  };
  return (
    <ConfigProvider
      drawer={{ mask: { closable: true } }}
      modal={{ mask: { closable: true } }}
      locale={i18n.language?.startsWith("zh") ? antdZhCn : antdEnUs}
      theme={{
        token: {
          colorPrimary: "#0067d1",
          colorText: "#191919",
          borderRadius: 4,
          controlHeight: 32,
          fontSize: 14,
        },
      }}
    >
      <main
        className="resource-space flex h-full min-h-0 flex-col bg-background p-6"
        data-testid="resource-repository"
        data-resource-type={target.tab}
      >
        <h1 className="mb-4 text-xl font-medium leading-7 tracking-normal text-[#191919]">
          {t("resourceCenter.title")}
        </h1>
        <Tabs
          activeKey={target.tab}
          onChange={(tab) =>
            navigate({
              tab: tab as ResourceRepositoryTarget["tab"],
              view: "repository",
            })
          }
          items={RESOURCE_REPOSITORY_TABS.map((tab) => ({
            key: tab,
            label: (
              <span className="flex items-center gap-1.5">
                {icons[tab]}
                {t(`resourceCenter.tab.${tab}`)}
              </span>
            ),
          }))}
        />
        {target.tab !== "review" && (
          // Keep 24px between visible texts across the row: the view tabs use a
          // 24px gutter; small round buttons carry 7px inline padding on each
          // side, so the filter gap is 10px (7 + 10 + 7) and the divider sits in
          // the middle of a 24px gap (12px + 1px + 4px + 7px).
          <div className="mb-3 flex shrink-0 flex-wrap items-center gap-x-3 gap-y-2">
            {showViewTabs && (
              <Tabs
                // The nav is content-sized, so an overflow "more" button widens it,
                // which makes the next measure decide nothing overflows and hide it
                // again (visible flicker). Two short tabs in a non-shrinking nav can
                // never overflow, so keep the overflow node out of the layout.
                className="shrink-0 [&_.ant-tabs-nav-operations]:!hidden [&>.ant-tabs-nav]:!mb-0 [&_.ant-tabs-tab+.ant-tabs-tab]:!ml-6"
                size="small"
                activeKey={view}
                onChange={(value) =>
                  navigate({
                    tab: target.tab,
                    view: value as ResourceRepositoryView,
                  })
                }
                items={[
                  { key: "repository", label: t("resourceCenter.all") },
                  { key: "mine", label: t("resourceCenter.mine") },
                ]}
              />
            )}
            <div
              className={`flex flex-wrap gap-2.5 ${showViewTabs ? "border-s border-border ps-1" : ""}`}
              role="group"
              aria-label={t(
                target.tab === "mcp"
                  ? "mcpTools.deploymentType.label"
                  : "repository.mine.filter.ownership"
              )}
            >
              {filterValues.map((value) => (
                <Button
                  key={value}
                  type="text"
                  shape="round"
                  size="small"
                  aria-pressed={activeFilter === value}
                  className={
                    activeFilter === value
                      ? "!bg-primary/10 !text-primary"
                      : undefined
                  }
                  onClick={() =>
                    updateQuery({
                      [filterKey]: value === "all" ? null : value,
                      page: null,
                    })
                  }
                >
                  {t(quickFilterLabels[value])}
                </Button>
              ))}
            </div>
          </div>
        )}
        <RepositoryPresentationContext.Provider value={presentation}>
          <div
            className="resource-repository-content min-h-0 flex-1 overflow-auto"
            key={`${identity}:${target.tab}:${view}`}
          >
            {target.tab === "agent" && <AgentSpace active />}
            {target.tab === "skill" &&
              (view === "mine" ? (
                <MySkill active />
              ) : (
                <SkillSpace
                  active
                  enhanced
                  sortByPublished={params.get("sort") === "latest"}
                />
              ))}
            {target.tab === "mcp" && (
              <McpContent
                view={view}
                sortByPublished={params.get("sort") === "latest"}
              />
            )}
            {target.tab === "review" && (
              <ResourceReviewCenter target={target} />
            )}
          </div>
        </RepositoryPresentationContext.Provider>
        {target.tab !== "review" && target.repositoryId && (
          <ResourceReviewCenter
            detailOnly
            target={{ ...target, resourceType: target.tab }}
          />
        )}
      </main>
    </ConfigProvider>
  );
}
