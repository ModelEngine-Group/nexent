// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { useState } from "react";
import { Flex, Input, Select, Pagination } from "antd";
import { useQuery } from "@tanstack/react-query";
import {
  useEvolutionText,
  useEvolutionAccess,
} from "@/hooks/evolution/useEvolution";
import { trajectoryService } from "@/services/trajectoryService";
import type { DiagnosisSource, TraceSource } from "@/types/evolution";

export function sourceName(source: DiagnosisSource) {
  if ("agent_evaluation_id" in source)
    return (
      "#" +
      source.agent_evaluation_id +
      " / #" +
      source.agent_evaluation_case_id
    );
  return (
    "#" +
    source.conversation_id +
    " / " +
    ("trajectory_id" in source
      ? source.trajectory_id
      : "#" + source.assistant_message_id)
  );
}

export function TracePicker({
  sources,
  select,
  loading,
  forValidation = false,
  agentId,
}: {
  forValidation?: boolean;
  agentId?: number;
  sources: DiagnosisSource[];
  select: (sources: TraceSource[]) => void;
  loading: boolean;
}) {
  const t = useEvolutionText();
  const { scope } = useEvolutionAccess();
  const [kind, setKind] = useState<"execution" | "conversation">(
    forValidation ? "conversation" : "execution"
  );
  const [page, setPage] = useState(1);
  const [opened, setOpened] = useState(false);
  const [conversation, setConversation] = useState("");
  const records = useQuery({
    queryKey: ["diagnosisSources", ...scope, kind, conversation, page, agentId],
    enabled: opened,
    queryFn: ({ signal }) =>
      trajectoryService.records(
        {
          view: kind,
          include_replies: kind === "conversation",
          agent_id: agentId ? String(agentId) : undefined,
          page,
          page_size: 50,
          conversation_id: conversation || undefined,
          tenant_id: scope[0],
        },
        signal
      ),
    gcTime: 0,
    retry: false,
  });
  const options = (records.data?.items ?? [])
    .flatMap((row) => {
      const label =
        row.root_agent_name ??
        row.conversation_title ??
        "#" + row.conversation_id;
      if (kind === "conversation")
        return (row.matched_replies ?? []).map((r) => ({
          source: r.source,
          label:
            label +
            " · v" +
            (r.agent_version_no ?? "?") +
            " · " +
            r.question_preview +
            (forValidation ? " · " + r.answer_preview : ""),
        }));
      return row.trajectory_id
        ? [
            {
              source: {
                conversation_id: Number(row.conversation_id),
                trajectory_id: row.trajectory_id,
              } as TraceSource,
              label:
                label +
                " · v" +
                (row.root_agent_version_no ?? "?") +
                " · " +
                (row.started_at ?? "") +
                " · " +
                t(
                  row.coverage?.complete
                    ? "diagnosis.complete"
                    : "diagnosis.incomplete_capture"
                ),
            },
          ]
        : [];
    })
    .filter(
      (o) => !sources.some((s) => sourceName(s) === sourceName(o.source))
    );
  return (
    <Flex wrap gap="small">
      <Select
        disabled={loading}
        value={kind}
        onChange={(v) => {
          setKind(v);
          setPage(1);
        }}
        options={["execution", "conversation"].map((value) => ({
          value,
          label: t("diagnosis." + value),
        }))}
      />
      {!forValidation && (
        <Input
          className="!w-40"
          placeholder={t("diagnosis.filter")}
          value={conversation}
          onChange={(e) => setConversation(e.target.value.replace(/\D/g, ""))}
        />
      )}
      <Select
        aria-label={t("diagnosis.pick")}
        className="min-w-64 flex-1"
        disabled={loading}
        placeholder={t("diagnosis.pick")}
        value={null}
        onOpenChange={setOpened}
        loading={records.isFetching}
        showSearch
        optionFilterProp="label"
        notFoundContent={
          records.isError ? t("diagnosis.unavailable") : undefined
        }
        options={options.map(({ source, label }, value) => ({
          value,
          label: forValidation ? label : sourceName(source) + " · " + label,
        }))}
        onChange={(i) =>
          select([
            ...sources.filter((s): s is TraceSource => "conversation_id" in s),
            options[Number(i)].source,
          ])
        }
      />
      {forValidation && records.data && (
        <Pagination
          size="small"
          current={page}
          total={records.data.total}
          pageSize={50}
          showSizeChanger={false}
          onChange={setPage}
          hideOnSinglePage
        />
      )}
    </Flex>
  );
}
