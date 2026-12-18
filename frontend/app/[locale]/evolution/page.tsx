// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { useState } from "react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useQuery } from "@tanstack/react-query";
import {
  Alert,
  Button,
  Checkbox,
  Empty,
  Flex,
  Input,
  Select,
  Spin,
  Table,
  Tabs,
  Typography,
} from "antd";
import { Plus, RefreshCw, Search } from "lucide-react";
import { TASK_STATES } from "@/const/evolution";
import { Artifacts } from "@/components/evolution/Artifacts";
import { candidateStep, taskLinkLabel } from "@/lib/evolution";
import { TaskBadge } from "@/components/evolution/TaskView";
import { StartTask } from "@/components/evolution/StartTask";
import {
  useEvolutionText,
  useEvolutionAccess,
  useEvolutionQuery,
  useEvolutionError,
  inProgress,
} from "@/hooks/evolution/useEvolution";
import { evolutionService } from "@/services/evolutionService";
import type { TaskFilters, TaskRow } from "@/types/evolution";

export default function EvolutionPage() {
  const access = useEvolutionAccess();
  const e = useEvolutionText();
  if (!access.ready) return <Spin />;
  if (!access.center) return <Alert type="error" title={e("forbidden")} />;
  return <Tasks key={access.scope.join(":")} />;
}

function Tasks() {
  const e = useEvolutionText();
  const fail = useEvolutionError();
  const { scope, observe, evaluation } = useEvolutionAccess();
  const router = useRouter();
  const search = useSearchParams();
  const query: TaskFilters = {
    page: Number(search.get("page")) || 1,
    page_size: Number(search.get("page_size")) || 10,
    kind: (search.get("kind") as TaskFilters["kind"]) || undefined,
    keyword: search.get("keyword") || undefined,
    agent_id: Number(search.get("agent_id")) || undefined,
    display_status: search.get("display_status") || undefined,
    pending_only: search.get("pending_only") === "true" || undefined,
  };
  const [artifact, setArtifact] = useState<number>();
  const [start, setStart] = useState(false);
  const from = encodeURIComponent(search.toString());
  const detailHref = (id: number) =>
    "/evolution/" + id + (from ? "?from=" + from : "");
  const patch = (change: TaskFilters) => {
    const params = new URLSearchParams();
    Object.entries({ ...query, page: 1, ...change }).forEach(([key, value]) => {
      if (value) params.set(key, String(value));
    });
    router.replace("/evolution?" + params.toString());
  };
  const filtered = !!(
    query.agent_id ||
    query.kind ||
    query.keyword ||
    query.display_status ||
    query.pending_only
  );
  const agents = useEvolutionQuery(["agents"], evolutionService.agents);
  const result = useQuery({
    queryKey: ["evolution", ...scope, "tasks", query],
    queryFn: () => evolutionService.tasks(query),
    retry: false,
    refetchInterval: ({ state }) =>
      state.data?.items.some(inProgress) ? 4000 : false,
  });
  return (
    <Flex vertical gap={16} className="p-6">
      <Flex justify="space-between" align="center">
        <div>
          <Typography.Title level={4}>{e("title")}</Typography.Title>
          <Typography.Text type="secondary">{e("taskHint")}</Typography.Text>
        </div>
        <Flex gap={8} align="center">
          {observe && evaluation && (
            <Link href="/observability?replies=1">{e("pickTraceCases")}</Link>
          )}
          <Button
            type="primary"
            icon={<Plus size={16} />}
            onClick={() => setStart(true)}
          >
            {e("new")}
          </Button>
        </Flex>
      </Flex>
      <Tabs
        activeKey={query.kind || "all"}
        onChange={(v) =>
          patch({ kind: v === "all" ? undefined : (v as TaskRow["kind"]) })
        }
        items={["all", "offline", "online"].map((key) => ({
          key,
          label: e(key),
        }))}
      />
      <Flex gap={12} wrap align="center">
        <Input
          allowClear
          className="!w-64"
          prefix={<Search size={15} />}
          placeholder={e("keyword")}
          value={query.keyword || ""}
          onChange={(ev) => patch({ keyword: ev.target.value })}
        />
        <Select
          allowClear
          showSearch={{ optionFilterProp: "label" }}
          className="min-w-44"
          placeholder={e("agent")}
          value={query.agent_id}
          loading={agents.isFetching}
          options={agents.data?.map((a) => ({
            value: a.agent_id,
            label: a.display_name || a.name,
          }))}
          onChange={(agent_id) => patch({ agent_id })}
        />
        <Select
          allowClear
          className="min-w-40"
          placeholder={e("state")}
          value={query.display_status}
          options={TASK_STATES.map((s) => ({
            value: s,
            label: e(s === "failed" ? "failedState" : s),
          }))}
          onChange={(display_status) => patch({ display_status })}
        />
        <Checkbox
          checked={!!query.pending_only}
          onChange={(ev) => patch({ pending_only: ev.target.checked })}
        >
          {e("pending")} {result.data?.pending_count}
        </Checkbox>
        {filtered && (
          <Button type="link" onClick={() => router.replace("/evolution")}>
            {e("reset")}
          </Button>
        )}
        <Button
          aria-label={e("load")}
          className="ml-auto"
          icon={<RefreshCw size={15} />}
          onClick={() => result.refetch()}
        />
      </Flex>
      {result.isError ? (
        <Alert type="error" title={fail(result.error)} />
      ) : (
        <Table<TaskRow>
          rowKey="task_id"
          loading={result.isFetching}
          dataSource={result.data?.items}
          size="middle"
          scroll={{ x: 1050 }}
          pagination={{
            current: query.page,
            pageSize: query.page_size,
            showSizeChanger: true,
            total: result.data?.total,
            onChange: (page, page_size) => patch({ page, page_size }),
          }}
          locale={{
            emptyText: (
              <Empty description={e(filtered ? "noMatch" : "empty")} />
            ),
          }}
          columns={[
            {
              title: e("name"),
              width: 260,
              render: (_, r) => (
                <div>
                  <Link href={detailHref(r.task_id)}>{r.title}</Link>
                  <div className="mt-1 truncate text-xs text-[var(--color-text-secondary)]">
                    {[
                      e(r.kind),
                      r.resolved_components?.map((c) => e(c)).join(" / ") ||
                        r.suggestion?.title,
                    ]
                      .filter(Boolean)
                      .join(" · ")}
                  </div>
                </div>
              ),
            },
            {
              title: e("agent"),
              render: (_, r) => (
                <>
                  {r.agent_name || "#" + r.agent_id}{" "}
                  {r.agent_version_no != null && " · v" + r.agent_version_no}
                </>
              ),
            },
            {
              title: e("source"),
              render: (_, r) =>
                r.kind === "online"
                  ? e(r.trigger === "auto" ? "autoTrace" : "manualTrace")
                  : r.source_summary?.evaluation_set_name ||
                    "#" + r.source_summary?.evaluation_set_id,
            },
            { title: e("state"), render: (_, r) => <TaskBadge task={r} /> },
            {
              title: e("validation"),
              render: (_, r) => {
                const v = r.validation_summary;
                if (
                  (r.status === "NO_IMPROVEMENT" ||
                    r.status === "FAILED" ||
                    r.display_status === "stale") &&
                  r.stop_reason
                ) {
                  return (
                    <Typography.Paragraph
                      className="!mb-0 text-xs"
                      ellipsis={{ rows: 2, tooltip: e(r.stop_reason) }}
                    >
                      {e(r.stop_reason)}
                    </Typography.Paragraph>
                  );
                }
                return v?.after_passed != null
                  ? v.before_passed +
                      "/" +
                      v.total +
                      " → " +
                      v.after_passed +
                      "/" +
                      v.total
                  : "—";
              },
            },
            {
              title: e("created"),
              render: (_, r) =>
                r.created_at ? new Date(r.created_at).toLocaleString() : "—",
            },
            {
              title: e("next"),
              fixed: "right",
              width: 116,
              align: "center",
              render: (_, r) => {
                const step = candidateStep(r);
                return r.display_candidate_id ? (
                  <Button type="link" onClick={() => setArtifact(r.task_id)}>
                    {e(step ?? "artifacts")}
                  </Button>
                ) : (
                  <Link
                    href={detailHref(r.task_id)}
                    className="inline-flex min-h-8 items-center whitespace-nowrap px-2"
                  >
                    {e(taskLinkLabel(r))}
                  </Link>
                );
              },
            },
          ]}
        />
      )}
      {artifact != null && (
        <Artifacts id={artifact} onClose={() => setArtifact(undefined)} />
      )}
      {start && <StartTask onClose={() => setStart(false)} />}
    </Flex>
  );
}
