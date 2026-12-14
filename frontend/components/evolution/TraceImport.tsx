// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { useState } from "react";
import { useRouter } from "next/navigation";
import {
  App,
  Alert,
  Button,
  Checkbox,
  Flex,
  Input,
  Modal,
  Segmented,
  Spin,
  Tag,
  Typography,
  Card,
} from "antd";
import {
  useEvolutionMutation,
  useEvolutionQuery,
  useEvolutionText,
  useEvolutionError,
  useReviewOrigin,
} from "@/hooks/evolution/useEvolution";
import { evaluationService } from "@/services/evaluationService";
import { evolutionService } from "@/services/evolutionService";
import { reviewedCases, sourceKey } from "@/lib/evolution";
import type { Source, StartValues, TraceDraft } from "@/types/evolution";
import { SetInput } from "./Inputs";

export function downloadJson(name: string, content: unknown) {
  const link = document.createElement("a");
  const url = URL.createObjectURL(
    new Blob([JSON.stringify(content, null, 2)], { type: "application/json" })
  );
  link.href = url;
  link.download = name + ".json";
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

// Only suggest a published target shared by the reviewed replies. The user
// can still select another agent or version in the offline task form.
function useTraceTarget(drafts: TraceDraft[]) {
  const id = drafts[0]?.agent_id;
  const version = drafts[0]?.agent_version_no;
  const sameAgent = !!id && drafts.every((d) => d.agent_id === id);
  const agents = useEvolutionQuery(
    ["agents"],
    evolutionService.agents,
    sameAgent
  );
  const agent_id =
    sameAgent && agents.data?.some((a) => a.agent_id === id) ? id : undefined;
  const sameVersion =
    !!agent_id &&
    !!version &&
    version > 0 &&
    drafts.every((d) => d.agent_version_no === version);
  const versions = useEvolutionQuery(
    ["versions", agent_id],
    () => evolutionService.versions(agent_id!),
    sameVersion
  );
  const agent_version_no =
    sameVersion &&
    versions.data?.some(
      (v) => v.version_no === version && v.status !== "DISABLED"
    )
      ? version
      : undefined;
  return {
    agent_id,
    agent_version_no,
    loading: agents.isLoading || versions.isLoading,
  };
}

export function TraceImport({
  sources,
  onClose,
  onConfigure,
}: {
  sources: Source[];
  onClose: () => void;
  onConfigure?: (seed: StartValues) => void;
}) {
  const { message } = App.useApp();
  const e = useEvolutionText();
  const fail = useEvolutionError();
  const router = useRouter();
  const origin = useReviewOrigin();
  const [existing, setExisting] = useState(true);
  const [setId, setSetId] = useState<number>();
  const [name, setName] = useState("");
  const [edits, edit] = useState<Record<string, Partial<TraceDraft>>>({});
  const target = existing ? setId : undefined;
  const preview = useEvolutionQuery(["trace", sources, target], () =>
    evaluationService.tracePreview(sources, target)
  );
  const rows = (preview.data?.drafts || []).map((d) => ({
    ...d,
    ...edits[sourceKey(d.source)],
  }));
  const checked = reviewedCases(rows);
  const { agent_id, agent_version_no, loading } = useTraceTarget(
    onConfigure ? rows.filter((d) => d.verified && !d.duplicate) : []
  );
  const write = useEvolutionMutation(evaluationService.traceImport, (r) => {
    if (onConfigure && !r.added_case_ids.length) {
      message.warning(e("noNewCases"));
      return;
    }
    message.success(
      e("added", {
        count: r.added_case_ids.length,
        skipped: r.skipped_sources.length,
      })
    );
    onClose();
    if (onConfigure) {
      onConfigure({
        evaluation_set_id: r.evaluation_set_id,
        focus_case_ids: r.added_case_ids,
        agent_id,
        agent_version_no,
      });
      return;
    }
    router.push(
      "/evaluation?tab=sets&set=" + r.evaluation_set_id + (origin?.query ?? "")
    );
  });
  return (
    <Modal
      open
      centered
      width={780}
      title={
        onConfigure ? e("startOffline") + " · " + e("review") : e("review")
      }
      onCancel={write.isPending ? undefined : onClose}
      closable={!write.isPending}
      styles={{ body: { maxHeight: "65vh", overflowY: "auto" } }}
      footer={
        <Flex gap={8} justify="end">
          <Button disabled={write.isPending} onClick={onClose}>
            {e("cancel")}
          </Button>
          <Button
            disabled={!checked.length || preview.isFetching}
            onClick={() => downloadJson("evaluation-cases", checked)}
          >
            {e("downloadCases")}
          </Button>
          <Button
            type="primary"
            loading={write.isPending}
            disabled={
              !checked.length ||
              loading ||
              preview.isFetching ||
              preview.isError ||
              (existing ? !target : !name.trim())
            }
            onClick={() =>
              write.mutate({
                ...(existing
                  ? { evaluation_set_id: target }
                  : { new_set_name: name.trim() }),
                cases: checked,
              })
            }
          >
            {e(onConfigure ? "importAndConfigure" : "import")}
          </Button>
        </Flex>
      }
    >
      <Flex vertical gap={12} inert={write.isPending}>
        {onConfigure && (
          <Alert type="info" showIcon title={e("offlineImportHint")} />
        )}
        <Segmented
          options={[
            { label: e("append"), value: "append" },
            { label: e("newSet"), value: "new" },
          ]}
          value={existing ? "append" : "new"}
          onChange={(v) => setExisting(v === "append")}
        />
        {existing ? (
          <SetInput
            value={{ evaluation_set_id: setId }}
            change={(v) => setSetId(v.evaluation_set_id)}
          />
        ) : (
          <Input
            placeholder={e("newSetName")}
            value={name}
            onChange={(ev) => setName(ev.target.value)}
          />
        )}
        <Typography.Text type="secondary">
          {e("selectedCases", {
            count: checked.length,
            available: rows.filter((r) => !r.duplicate).length,
          })}
        </Typography.Text>
        {onConfigure && !!checked.length && !loading && !agent_version_no && (
          <Typography.Text type="secondary">
            {e("chooseTraceTarget")}
          </Typography.Text>
        )}
        {onConfigure && !!rows.length && rows.every((d) => d.duplicate) && (
          <Alert type="warning" showIcon title={e("noNewCases")} />
        )}
        {preview.isFetching && <Spin />}
        {preview.error && (
          <Alert
            type="error"
            title={fail(preview.error)}
            action={
              <Button onClick={() => preview.refetch()}>{e("load")}</Button>
            }
          />
        )}
        {preview.data?.missing.map((m, i) => (
          <Alert
            key={i}
            type="warning"
            title={e("missingData") + " · " + e(m.reason)}
          />
        ))}
        {rows.map((d) => {
          const id = sourceKey(d.source);
          const update = (patch: Partial<TraceDraft>) =>
            edit((prev) => ({
              ...prev,
              [id]: { ...prev[id], verified: false, ...patch },
            }));
          return (
            <Card
              key={id}
              size="small"
              title={
                <span>
                  #{d.source.conversation_id} · {d.source.assistant_message_id}{" "}
                  {d.agent_version_no != null && " · v" + d.agent_version_no}
                </span>
              }
              extra={
                d.duplicate ? (
                  <Tag>{e("duplicate")}</Tag>
                ) : (
                  <Checkbox
                    checked={!!d.verified}
                    disabled={!d.label.answer.trim()}
                    onChange={(ev) => update({ verified: ev.target.checked })}
                  >
                    {e("reviewed")}
                  </Checkbox>
                )
              }
            >
              <Flex vertical gap={8}>
                {d.inputs.context && (
                  <Typography.Paragraph>
                    {d.inputs.context}
                  </Typography.Paragraph>
                )}
                <strong>{d.inputs.query}</strong>
                {d.inputs.attachment_refs?.length ? (
                  <span>{d.inputs.attachment_refs.join(" · ")}</span>
                ) : null}
                <Typography.Paragraph
                  type="secondary"
                  ellipsis={{ rows: 2, expandable: true }}
                >
                  {e("answer")} · {d.answer || "—"}
                </Typography.Paragraph>
                {(d.opinion_flag || d.comment) && (
                  <span>
                    {d.opinion_flag && e(d.opinion_flag)} {d.comment}
                  </span>
                )}
                {!d.duplicate && (
                  <>
                    <label>
                      {e("expected")}
                      <Input.TextArea
                        value={d.label.answer}
                        rows={2}
                        onChange={(ev) =>
                          update({
                            label: { ...d.label, answer: ev.target.value },
                          })
                        }
                      />
                    </label>
                    <label>
                      {e("requirements")}
                      <Input.TextArea
                        rows={2}
                        value={d.label.requirements?.join("\n") || ""}
                        onChange={(ev) =>
                          update({
                            label: {
                              ...d.label,
                              requirements: ev.target.value.split("\n"),
                            },
                          })
                        }
                      />
                    </label>
                  </>
                )}
              </Flex>
            </Card>
          );
        })}
      </Flex>
    </Modal>
  );
}
