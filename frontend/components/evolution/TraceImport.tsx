// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { useId, useState } from "react";
import { useRouter } from "next/navigation";
import {
  App,
  Alert,
  Button,
  Checkbox,
  Collapse,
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
import { reviewedCases, sourceKey } from "@/lib/evolution";
import type { Source, TraceDraft, TaskTraceDraft } from "@/types/evolution";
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

export function TraceImport({
  sources,
  onClose,
}: {
  sources: Source[];
  onClose: () => void;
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
  const write = useEvolutionMutation(evaluationService.traceImport, (r) => {
    message.success(
      e("added", {
        count: r.added_case_ids.length,
        skipped: r.skipped_sources.length,
      })
    );
    onClose();
    router.push(
      "/evaluation?tab=sets&set=" + r.evaluation_set_id + (origin?.query ?? "")
    );
  });
  return (
    <Modal
      open
      centered
      width={780}
      title={e("review")}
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
              preview.isFetching ||
              preview.isError ||
              (existing ? !target : !name.trim())
            }
            onClick={() =>
              write.mutate({
                ...(existing
                  ? { evaluation_set_id: target }
                  : { new_set_name: name.trim() }),
                cases: checked.map((row) => ({
                  ...row,
                  review: "human_verified" as const,
                })),
              })
            }
          >
            {e("import")}
          </Button>
        </Flex>
      }
    >
      <Flex vertical gap={12} inert={write.isPending}>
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
        <Typography.Text type="secondary">{e("criteriaHint")}</Typography.Text>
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
        {rows.map((d, i) => {
          const id = sourceKey(d.source);
          const update = (patch: Partial<TraceDraft>) =>
            edit((prev) => ({
              ...prev,
              [id]: { ...prev[id], ...patch },
            }));
          return (
            <Card
              key={id}
              size="small"
              title={
                <Flex align="center" gap={8} wrap>
                  <span>
                    {e("caseNo")} {i + 1}
                  </span>
                  <span className="text-xs font-normal text-[var(--color-text-secondary)]">
                    {e("reviewSource", {
                      conversation: d.source.conversation_id,
                      reply: d.source.assistant_message_id,
                    })}
                    {d.agent_version_no != null && " · v" + d.agent_version_no}
                  </span>
                </Flex>
              }
              extra={
                d.duplicate ? (
                  <Tag>{e("duplicate")}</Tag>
                ) : (
                  <Button
                    type="link"
                    size="small"
                    onClick={() => update({ excluded: !d.excluded })}
                  >
                    {e(d.excluded ? "restoreCase" : "removeCase")}
                  </Button>
                )
              }
            >
              <Flex vertical gap={8}>
                <ReviewConversation draft={d} />
                {!d.excluded && !d.duplicate && (
                  <ReviewFields
                    draft={d}
                    update={update}
                    shared={{
                      refs:
                        preview.data?.drafts[i].inputs.attachment_refs ?? [],
                      change: (inputs) => update({ inputs }),
                    }}
                  />
                )}
              </Flex>
            </Card>
          );
        })}
      </Flex>
    </Modal>
  );
}

function ReviewConversation({ draft }: { draft: TraceDraft }) {
  const e = useEvolutionText();
  const { answer, comment, opinion_flag: rating } = draft;
  return (
    <dl className="m-0 grid grid-cols-[auto_minmax(0,1fr)] gap-x-4 gap-y-2 text-[var(--color-text-secondary)]">
      <dt>{e("diagnosis.question")}</dt>
      <dd className="m-0 whitespace-pre-wrap break-words font-semibold text-[var(--color-text-primary)]">
        {draft.inputs.query}
      </dd>
      {!draft.excluded && !draft.duplicate && (
        <>
          <dt>{e("reviewAnswer")}</dt>
          <dd className="m-0 whitespace-pre-wrap break-words">
            <Typography.Paragraph
              style={{ marginBottom: 0 }}
              ellipsis={{ rows: 3, expandable: true }}
            >
              {answer || "—"}
            </Typography.Paragraph>
          </dd>
          {rating && (
            <>
              <dt>{e("reviewRating")}</dt>
              <dd className="m-0">
                <Tag color={rating === "Y" ? "success" : "warning"}>
                  {e(rating)}
                </Tag>
              </dd>
            </>
          )}
          {comment?.trim() && (
            <>
              <dt>{e("reviewComment")}</dt>
              <dd className="m-0 whitespace-pre-wrap break-words text-[var(--color-text-primary)]">
                {comment}
              </dd>
            </>
          )}
        </>
      )}
    </dl>
  );
}

function ReviewFields({
  draft: d,
  shared,
  update,
}: {
  draft: TaskTraceDraft;
  shared: { refs: string[]; change: (inputs: TraceDraft["inputs"]) => void };
  update: (patch: Pick<TraceDraft, "label">) => void;
}) {
  const e = useEvolutionText();
  const answerId = useId();
  const requirements = (
    <label>
      {e("scoreRequirements")}
      <Input.TextArea
        maxLength={5000}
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
  );
  return (
    <>
      {!d.duplicate && (
        <>
          <div className={"border-t border-[var(--color-border)] pt-2"}>
            <Flex align="center" gap={8} wrap className="mb-1">
              <label htmlFor={answerId} className={"font-semibold"}>
                {e("referenceOptional")}
              </label>
              {!d.label.answer.trim() &&
                !d.label.requirements?.some((r) => r.trim()) && (
                  <Tag>{e("criteriaPending")}</Tag>
                )}
              {!!d.answer?.trim() && d.answer.length <= 5000 && (
                <Button
                  className="ms-auto"
                  type="link"
                  size="small"
                  onClick={() =>
                    update({ label: { ...d.label, answer: d.answer! } })
                  }
                >
                  {e("useOriginalAnswer")}
                </Button>
              )}
            </Flex>
            <Input.TextArea
              id={answerId}
              maxLength={5000}
              value={d.label.answer}
              rows={2}
              placeholder={e("reviewAnswerHint")}
              onChange={(ev) =>
                update({
                  label: { ...d.label, answer: ev.target.value },
                })
              }
            />
          </div>
          {
            <Collapse
              size="small"
              items={[
                {
                  key: "advanced",
                  label: e(
                    shared.refs.length ? "reviewExtrasFiles" : "reviewExtras"
                  ),
                  children: (
                    <Flex vertical gap={8}>
                      {requirements}
                      <label>
                        {e("taskContext")}
                        <Input.TextArea
                          maxLength={12000}
                          rows={2}
                          value={d.inputs.context ?? ""}
                          onChange={(ev) =>
                            shared.change({
                              ...d.inputs,
                              context: ev.target.value,
                            })
                          }
                        />
                      </label>
                      {shared.refs.length > 0 && (
                        <Checkbox.Group
                          options={shared.refs}
                          value={d.inputs.attachment_refs}
                          onChange={(refs) =>
                            shared.change({
                              ...d.inputs,
                              attachment_refs: refs,
                            })
                          }
                        />
                      )}
                    </Flex>
                  ),
                },
              ]}
            />
          }
        </>
      )}
    </>
  );
}
