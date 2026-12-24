// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { useId, useState } from "react";
import { useQuery } from "@tanstack/react-query";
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
  useEvolutionAccess,
  useEvolutionQuery,
  useEvolutionText,
  useEvolutionError,
  useReviewOrigin,
} from "@/hooks/evolution/useEvolution";
import { evaluationService } from "@/services/evaluationService";
import {
  reviewedCases,
  sourceKey,
  orderedTaskCases,
  taskInputKey,
} from "@/lib/evolution";
import type {
  Source,
  TraceDraft,
  TaskTraceDraft,
  TraceSource,
  TaskTraceReview,
} from "@/types/evolution";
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
  shared?: { refs: string[]; change: (inputs: TraceDraft["inputs"]) => void };
  update: (patch: Pick<TraceDraft, "label">) => void;
}) {
  const e = useEvolutionText();
  const answerId = useId();
  const requirements = (
    <label>
      {e(shared ? "scoreRequirements" : "requirements")}
      <Input.TextArea
        maxLength={shared ? 5000 : undefined}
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
      {!shared && (
        <>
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
        </>
      )}
      {!d.duplicate && (
        <>
          <div
            className={
              shared ? "border-t border-[var(--color-border)] pt-2" : undefined
            }
          >
            <Flex align="center" gap={8} wrap className="mb-1">
              <label
                htmlFor={answerId}
                className={shared ? "font-semibold" : undefined}
              >
                {e(shared ? "referenceOptional" : "expected")}
              </label>
              {shared &&
                !d.label.answer.trim() &&
                !d.label.requirements?.some((r) => r.trim()) && (
                  <Tag>{e("criteriaPending")}</Tag>
                )}
              {shared && !!d.answer?.trim() && d.answer.length <= 5000 && (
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
              maxLength={shared ? 5000 : undefined}
              value={d.label.answer}
              rows={2}
              placeholder={shared ? e("reviewAnswerHint") : undefined}
              onChange={(ev) =>
                update({
                  label: { ...d.label, answer: ev.target.value },
                })
              }
            />
          </div>
          {shared ? (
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
          ) : (
            requirements
          )}
        </>
      )}
    </>
  );
}

// The calling task owns target/control assignment and persistence.
export function TraceTaskEditor({
  sources,
  onClose,
  onReview,
}: {
  sources: TraceSource[];
  onClose: () => void;
  onReview: (review: TaskTraceReview) => void;
}) {
  const e = useEvolutionText();
  const { scope, observe } = useEvolutionAccess();
  const fail = useEvolutionError();
  const preview = useQuery({
    queryKey: ["traceTaskPreview", ...scope, sources],
    enabled: observe && sources.length > 0,
    queryFn: ({ signal }) =>
      evaluationService.tracePreview(sources, undefined, "task", signal),
    gcTime: 0,
    retry: false,
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
  });
  return (
    <Modal
      open
      centered
      width={780}
      title={e("taskMaterial")}
      footer={null}
      onCancel={onClose}
      styles={{ body: { maxHeight: "65vh", overflowY: "auto" } }}
    >
      {!observe && <Alert type="error" title={e("forbidden")} />}
      {!sources.length && <Alert type="info" title={e("missingData")} />}
      {preview.isLoading && <Spin />}
      {preview.error && (
        <Alert
          type="error"
          title={fail(preview.error)}
          action={
            <Button onClick={() => preview.refetch()}>{e("load")}</Button>
          }
        />
      )}
      {observe && preview.data && (
        <TaskReviewForm
          key={JSON.stringify([scope, sources, preview.dataUpdatedAt])}
          drafts={preview.data.drafts}
          missing={preview.data.missing}
          onReview={onReview}
          onClose={onClose}
        />
      )}
    </Modal>
  );
}

function TaskReviewForm({
  drafts,
  missing,
  onReview,
  onClose,
}: {
  drafts: TaskTraceDraft[];
  missing: TaskTraceReview["missing"];
  onReview: (review: TaskTraceReview) => void;
  onClose: () => void;
}) {
  const e = useEvolutionText();
  const [rows, setRows] = useState(drafts);
  const cases: TaskTraceReview["cases"] = [];
  const fingerprints = new Set<string>();
  for (const [index, draft] of rows.entries()) {
    if (!draft.verified) continue;
    const original = drafts[index];
    const { source, session_id, turn_order } = original;
    const inputs = {
      ...draft.inputs,
      query: draft.inputs.query.trim(),
      context: draft.inputs.context?.trim() || undefined,
    };
    const label = {
      answer: draft.label.answer.trim(),
      requirements: draft.label.requirements
        ?.map((r) => r.trim())
        .filter(Boolean),
    };
    fingerprints.add(taskInputKey(inputs));
    cases.push({
      source,
      inputs,
      label,
      session_id,
      turn_order,
      review: "human_verified",
      reference: {
        inputs: original.inputs,
        answer: original.answer,
        opinion_flag: original.opinion_flag,
        comment: original.comment,
      },
    });
  }
  const duplicate = cases.length > fingerprints.size;
  return (
    <Flex vertical gap="middle">
      <Alert type="info" title={e("taskMaterialHint")} />
      {missing.map((m) => (
        <Alert
          key={sourceKey(m.source)}
          type="warning"
          title={sourceKey(m.source) + " · " + e(m.reason)}
        />
      ))}
      {rows.map((d, i) => {
        const update = (patch: Partial<TaskTraceDraft>) =>
          setRows((prev) =>
            prev.map((row, index) =>
              index === i ? { ...row, verified: false, ...patch } : row
            )
          );
        const valid =
          !!d.inputs.query.trim() &&
          d.inputs.query.trim().length <= 2000 &&
          (d.inputs.context?.length ?? 0) <= 12000 &&
          (!!d.label.answer.trim() ||
            d.label.requirements?.some((r) => r.trim()));
        return (
          <Card
            key={sourceKey(d.source)}
            size="small"
            title={sourceKey(d.source)}
            extra={
              <Checkbox
                checked={!!d.verified}
                disabled={!valid}
                onChange={(ev) => update({ verified: ev.target.checked })}
              >
                {e("confirmMaterial")}
              </Checkbox>
            }
          >
            <Flex vertical gap="small">
              {d.session_id && (
                <Typography.Text type="secondary">
                  {d.session_id} · {d.turn_order}
                </Typography.Text>
              )}
              {d.missing?.map((reason) => (
                <Alert
                  key={reason}
                  type="warning"
                  title={e(
                    reason === "query" ? "missingQuery" : "contextTruncated"
                  )}
                />
              ))}
              <label>
                {e("taskQuery")}
                <Input.TextArea
                  maxLength={2000}
                  value={d.inputs.query}
                  onChange={(ev) =>
                    update({ inputs: { ...d.inputs, query: ev.target.value } })
                  }
                />
              </label>
              <label>
                {e("taskContext")}
                <Input.TextArea
                  maxLength={12000}
                  value={d.inputs.context ?? ""}
                  onChange={(ev) =>
                    update({
                      inputs: { ...d.inputs, context: ev.target.value },
                    })
                  }
                />
              </label>
              {drafts[i].inputs.attachment_refs?.map((ref) => (
                <Checkbox
                  key={ref}
                  checked={d.inputs.attachment_refs?.includes(ref)}
                  onChange={(ev) => {
                    const selected = new Set(d.inputs.attachment_refs);
                    if (ev.target.checked) selected.add(ref);
                    else selected.delete(ref);
                    update({
                      inputs: {
                        ...d.inputs,
                        attachment_refs: drafts[
                          i
                        ].inputs.attachment_refs?.filter((r) =>
                          selected.has(r)
                        ),
                      },
                    });
                  }}
                >
                  {ref}
                </Checkbox>
              ))}
              <ReviewFields draft={d} update={update} />
            </Flex>
          </Card>
        );
      })}
      {duplicate && <Alert type="warning" title={e("duplicateMaterial")} />}
      <Flex gap="small" justify="end">
        <Button onClick={onClose}>{e("cancel")}</Button>
        <Button
          type="primary"
          disabled={!cases.length || duplicate}
          onClick={() => {
            onReview({ cases: orderedTaskCases(cases), missing });
            onClose();
          }}
        >
          {e("useMaterial")}
        </Button>
      </Flex>
    </Flex>
  );
}
