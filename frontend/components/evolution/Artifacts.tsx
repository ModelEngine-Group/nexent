// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { useState, useRef, useLayoutEffect } from "react";
import {
  Alert,
  Button,
  Drawer,
  Empty,
  Flex,
  Segmented,
  Select,
  Space,
  Spin,
  Tag,
  Typography,
  Table,
  Collapse,
} from "antd";
import { ArrowLeft, ArrowRight, GitCompare, History } from "lucide-react";
import {
  useEvolutionText,
  useTask,
  useCandidate,
  useEvolutionError,
} from "@/hooks/evolution/useEvolution";
import type {
  EvolutionTask,
  EvolutionAttempt,
  EvolutionCandidate,
} from "@/types/evolution";
import {
  artifactDiff,
  artifactKey,
  candidateFor,
  revisionKey,
  resolveRevision,
} from "@/lib/evolution";
import { CandidateActions } from "./CandidateActions";
import {
  Diff,
  CaseEvidence,
  Verification,
  ReleaseInfo,
  EvaluationScope,
} from "./Evidence";

interface ArtifactProps {
  id: number;
  candidateId?: number;
  resumeSet?: number;
  initialKey?: string;
  onClose: () => void;
}

export function Artifacts(props: ArtifactProps) {
  const task = useTask(props.id);
  const e = useEvolutionText();
  const fail = useEvolutionError();
  if (!task.data || task.error || !candidateFor(task.data))
    return (
      <Drawer open size={1060} title={e("artifacts")} onClose={props.onClose}>
        {task.isPending ? (
          <Spin />
        ) : task.error ? (
          <Alert
            type="error"
            title={fail(task.error)}
            action={<Button onClick={() => task.refetch()}>{e("load")}</Button>}
          />
        ) : (
          <Empty description={e("noChange")} />
        )}
      </Drawer>
    );
  return <Comparison key={props.id} task={task.data} {...props} />;
}

type Row = EvolutionAttempt & { candidate_id: number };
type Full = { id: number; left: number; expanded: boolean };
type Item = { key: string; id: number; left: number };
function Comparison({
  task,
  candidateId,
  resumeSet,
  initialKey,
  onClose,
}: ArtifactProps & { task: EvolutionTask }) {
  const e = useEvolutionText();
  const fail = useEvolutionError();
  const rows = task.attempts.filter((a): a is Row => !!a.candidate_id);
  const row = (id?: number | null) => rows.find((r) => r.candidate_id === id);
  const label = (id?: number | null) =>
    id ? "C" + (rows.findIndex((r) => r.candidate_id === id) + 1) : "B0";
  const revision = (n?: number) => e("revision", { n: n ?? 0 });
  const groups = new Map<string, Row[]>();
  for (const r of rows)
    if (r.artifact_revision) {
      const key = revisionKey(r.artifact_revision);
      groups.set(key, [...(groups.get(key) || []), r]);
    }
  const [full, setFull] = useState<Full>({
    id: row(candidateId)?.candidate_id || candidateFor(task)!,
    left: 0,
    expanded: false,
  });
  const [source, showSource] = useState<Full>();
  const selection = (key: string, base: Full): Item => {
    const history = groups.get(key)!;
    const used = resolveRevision(rows, base.id, key);
    const other = resolveRevision(rows, base.left, key);
    const current = used ?? other ?? history.at(-1)!;
    const parent = history.find(
      (r) =>
        r.artifact_revision!.revision_no ===
        current.artifact_revision?.parent_revision_no
    );
    return {
      key,
      id: current.candidate_id!,
      left:
        used && other && other !== used
          ? other.candidate_id!
          : parent?.candidate_id || 0,
    };
  };
  const [item, setItem] = useState<Item | undefined>(() =>
    initialKey && groups.has(initialKey)
      ? selection(initialKey, full)
      : undefined
  );
  const [showItems, setShowItems] = useState(
    !!initialKey && groups.has(initialKey)
  );
  const [direct, setDirect] = useState(showItems);
  const inspecting = showItems && !source && !!item;
  const active = source ?? full;
  const setActive = source ? showSource : setFull;
  const rightId = inspecting ? item.id : active.id;
  const leftId = inspecting ? item.left : active.left;
  const right = useCandidate(rightId, task);
  const left = useCandidate(leftId, task);
  const current = row(rightId);
  const target = right.data;
  const sourceRow = current?.artifact_revision;
  const rev = (id: number) => revision(row(id)?.artifact_revision?.revision_no);
  const rightLabel = label(rightId);
  const leftLabel = label(leftId);
  const parent = inspecting
    ? (groups
        .get(item.key)
        ?.find(
          (r) =>
            r.artifact_revision?.revision_no === sourceRow?.parent_revision_no
        )?.candidate_id ?? 0)
    : (current?.parent_id ?? 0);
  const previous = inspecting
    ? groups
        .get(item.key)
        ?.find(
          (r) =>
            r.artifact_revision?.revision_no ===
            (sourceRow?.revision_no ?? 0) - 1
        )?.candidate_id
    : undefined;
  const options = (inspecting ? (groups.get(item.key) ?? []) : rows).filter(
    (a) => a.candidate_id !== rightId
  );
  const error = right.error || left.error;
  const loading = right.isPending || (!!leftId && left.isPending);
  const diff = artifactDiff(
    left.data?.cumulative_diff ?? [],
    target?.cumulative_diff ?? []
  ).filter((c) => !inspecting || artifactKey(c) === item.key);
  const used = inspecting
    ? resolveRevision(rows, full.id, item.key)
    : undefined;
  const content = useRef<HTMLDivElement>(null);
  const scroll = useRef({ item: 0, full: 0, source: 0 });
  const mode = source ? "source" : inspecting ? "item" : "full";
  const remember = () => {
    scroll.current[mode] = content.current?.scrollTop ?? 0;
  };
  useLayoutEffect(() => {
    if (content.current && !loading)
      content.current.scrollTop = scroll.current[mode];
  }, [mode, rightId, loading]);
  const openItem = (key?: string) => {
    remember();
    if (source && key) {
      setFull(source);
      scroll.current.full = scroll.current.source;
    }
    showSource(undefined);
    const firstKey =
      key ??
      (current?.artifact_revision && revisionKey(current.artifact_revision)) ??
      Array.from(groups.keys())[0];
    if ((key || !item) && firstKey && groups.has(firstKey)) {
      setItem(selection(firstKey, active));
      scroll.current.item = 0;
    }
    setShowItems(true);
  };
  const back = () => {
    remember();
    setDirect(false);
    setShowItems(false);
    showSource(undefined);
  };
  const selectFull = (id: number) => {
    if (id === active.id) return;
    scroll.current.full = 0;
    setFull({
      id,
      left: id === active.left ? 0 : active.left,
      expanded: false,
    });
    setDirect(false);
    showSource(undefined);
    setShowItems(false);
    setItem(undefined);
  };
  const compare = (id: number) =>
    inspecting
      ? setItem({ ...item, left: id })
      : setActive({ ...active, left: id });
  const describe = (a: Row) => {
    if (a.candidate_id === task.approved_candidate_id)
      return e(a.candidate_status === "PUBLISHED" ? "published" : "approved");
    if (a.candidate_status === "REJECTED" || a.result === "REJECTED")
      return e("rejected");
    if (
      a.candidate_id === task.selected_candidate_id &&
      !task.approved_candidate_id
    )
      return e("selected");
    return e((a.candidate_status || a.result).toLowerCase());
  };
  const count = item ? (groups.get(item.key) ?? []) : [];
  const publication =
    task.release?.agent_version_no ?? target?.release?.agent_version_no;
  const tip = publication
    ? label(task.approved_candidate_id) +
      " · " +
      e("published") +
      " v" +
      publication
    : task.approved_candidate_id
      ? label(task.approved_candidate_id) + " · " + e(task.display_status)
      : inspecting
        ? e("scopeOnly")
        : e(target?.status?.toLowerCase() || task.display_status);
  const classFor = (selected: boolean) =>
    "block w-full cursor-pointer rounded-md border p-3 text-left hover:bg-[var(--color-hover)] " +
    (selected
      ? "border-[var(--color-brand)] bg-[var(--color-info-subtler)] text-[var(--color-brand)]"
      : "border-transparent");
  return (
    <Drawer
      open
      size={1060}
      onClose={onClose}
      styles={{ body: { padding: 0, overflow: "hidden" } }}
      title={
        <Space>
          <GitCompare size={18} />
          {e("artifacts")}
          <Typography.Text type="secondary" ellipsis className="max-w-80">
            {task.title}
          </Typography.Text>
        </Space>
      }
      extra={
        <Segmented
          value={inspecting ? "item" : "full"}
          options={[
            { label: e("compare"), value: "full" },
            { label: e("byItem"), value: "item", disabled: !groups.size },
          ]}
          onChange={(mode) => (mode === "full" ? back() : openItem())}
        />
      }
      footer={
        <Flex wrap align="center" justify="space-between" gap={8}>
          <Typography.Text type="secondary">{tip}</Typography.Text>
          <Space wrap>
            <Button onClick={onClose}>{e("close")}</Button>
            <EvaluationScope scope={task.evaluation_scope} />
            {inspecting && (
              <Button
                type="primary"
                icon={!direct && <ArrowLeft size={15} />}
                onClick={back}
              >
                {e(direct ? "openFull" : "backTo", {
                  candidate: label(full.id),
                })}
              </Button>
            )}
            {source && (
              <Button
                icon={<ArrowLeft size={15} />}
                onClick={() => showSource(undefined)}
              >
                {e("returnRevision")}
              </Button>
            )}
            {!inspecting &&
              !loading &&
              !error &&
              current &&
              target &&
              target.task_id === task.task_id && (
                <CandidateActions
                  key={target.candidate_id}
                  candidate={target}
                  task={task}
                  label={rightLabel}
                  resumeSet={candidateId === rightId ? resumeSet : undefined}
                  onSelect={selectFull}
                />
              )}
          </Space>
        </Flex>
      }
    >
      <div className="grid h-full grid-cols-[230px_minmax(0,1fr)]">
        <aside className="overflow-y-auto border-r border-[var(--color-border)] bg-[var(--color-bg-2)] p-4">
          <Space className="mb-3">
            <History size={16} />
            <strong>{e(inspecting ? "revisions" : "history")}</strong>
          </Space>
          <div className="mb-4 text-sm text-[var(--color-text-secondary)]">
            {task.agent_name || "#" + task.agent_id} · {e("baseline")} v
            {task.base_version ?? task.agent_version_no ?? "—"}
          </div>
          {inspecting
            ? Array.from(groups, ([key, items]) => (
                <button
                  className={classFor(item.key === key)}
                  aria-pressed={item.key === key}
                  key={key}
                  onClick={() => item.key !== key && openItem(key)}
                >
                  <strong>
                    {e("group." + items[0].artifact_revision!.kind)}{" "}
                    {items[0].artifact_revision?.binding_id &&
                      "#" + items[0].artifact_revision?.binding_id}
                  </strong>
                  <div>
                    {items.length} ·{" "}
                    {e(items.at(-1)!.artifact_revision!.component)}
                  </div>
                </button>
              ))
            : rows.map((a) => (
                <button
                  className={classFor(a.candidate_id === active.id)}
                  aria-pressed={a.candidate_id === active.id}
                  key={a.candidate_id}
                  onClick={() => selectFull(a.candidate_id)}
                >
                  <Flex justify="space-between" align="center">
                    <strong>{label(a.candidate_id)}</strong>
                    <Tag
                      color={
                        a.candidate_status === "REJECTED"
                          ? "error"
                          : a.candidate_status === "DRAFT"
                            ? "default"
                            : "success"
                      }
                    >
                      {describe(a)}
                    </Tag>
                  </Flex>
                  <div className="mt-1">
                    {e(
                      a.component ||
                        a.artifact_revision?.component ||
                        "candidate"
                    )}
                  </div>
                  <small>
                    {e("base")} {label(a.parent_id)}
                  </small>
                </button>
              ))}
        </aside>
        <div ref={content} className="min-w-0 overflow-auto p-6">
          <Flex vertical gap={16}>
            {inspecting && (
              <>
                <Flex justify="space-between">
                  <strong>
                    {target?.delta.name || e(sourceRow?.component || "object")}
                  </strong>
                  <Typography.Text type="secondary">
                    {e(
                      used && used.candidate_id !== full.id
                        ? "inherited"
                        : "useRevision",
                      {
                        candidate: label(full.id),
                        n: used?.artifact_revision?.revision_no ?? 0,
                      }
                    )}
                  </Typography.Text>
                </Flex>
                <Table<Row>
                  size="small"
                  pagination={false}
                  rowKey="candidate_id"
                  dataSource={count}
                  rowClassName={(a) =>
                    a.candidate_id === rightId ? "ant-table-row-selected" : ""
                  }
                  onRow={(a) => ({
                    className: "cursor-pointer",
                    onClick: () => {
                      if (a.candidate_id !== rightId)
                        setItem(
                          selection(item.key, {
                            ...full,
                            id: a.candidate_id,
                            left: 0,
                          })
                        );
                    },
                  })}
                  columns={[
                    {
                      title: e("referenceItem"),
                      render: (_, a) => (
                        <Button
                          type="link"
                          onClick={() =>
                            setItem(
                              selection(item.key, {
                                ...full,
                                id: a.candidate_id,
                                left: 0,
                              })
                            )
                          }
                        >
                          {rev(a.candidate_id)}
                        </Button>
                      ),
                    },
                    {
                      title: e("source"),
                      render: (_, a) => label(a.candidate_id),
                    },
                    {
                      title: e("base"),
                      render: (_, a) =>
                        revision(a.artifact_revision?.parent_revision_no),
                    },
                    {
                      title: e("field"),
                      render: (_, a) => e(a.artifact_revision!.component),
                    },
                    { title: e("status"), render: (_, a) => describe(a) },
                  ]}
                />
                <strong>{e("itemDiff")}</strong>
              </>
            )}
            <Flex align="center" gap={10} wrap>
              {!options.length ? (
                <span>
                  {inspecting ? revision(0) : "B0"} · {e("baseline")}
                </span>
              ) : (
                <Select
                  className="min-w-48"
                  aria-label={e(inspecting ? "referenceItem" : "reference")}
                  value={leftId}
                  onChange={compare}
                  options={[
                    {
                      value: 0,
                      label:
                        (inspecting ? revision(0) : "B0") +
                        " · " +
                        e("baseline"),
                    },
                    ...options.map((a) => ({
                      value: a.candidate_id,
                      label: inspecting
                        ? rev(a.candidate_id) + " · " + label(a.candidate_id)
                        : label(a.candidate_id) +
                          " · " +
                          e(a.component || "candidate"),
                    })),
                  ]}
                />
              )}
              <ArrowRight size={16} />
              <strong>
                {inspecting
                  ? rev(rightId) + " · " + rightLabel
                  : rightLabel + " · " + e(current?.component || "candidate")}
              </strong>
              {inspecting ? (
                previous && previous !== parent ? (
                  <Button
                    type="link"
                    onClick={() =>
                      compare(leftId === previous ? parent : previous)
                    }
                  >
                    {e(
                      leftId === previous ? "compareParent" : "comparePrevious"
                    )}
                  </Button>
                ) : null
              ) : (
                !!parent && (
                  <Button
                    type="link"
                    onClick={() => compare(leftId === parent ? 0 : parent)}
                  >
                    {e(leftId === parent ? "baseCompare" : "onlyRound")}
                  </Button>
                )
              )}
            </Flex>
            {loading ? (
              <Spin />
            ) : error ? (
              <Alert
                type="error"
                title={fail(error)}
                action={
                  <Button
                    onClick={() => {
                      void right.refetch();
                      if (leftId) void left.refetch();
                    }}
                  >
                    {e("load")}
                  </Button>
                }
              />
            ) : (
              target && (
                <>
                  {target.release && (
                    <ReleaseInfo
                      release={target.release}
                      source={task.source_summary}
                    />
                  )}
                  {left.data ? (
                    <div className="grid grid-cols-2 gap-4">
                      <Flex vertical gap={8} className="min-w-0">
                        <strong>
                          {leftLabel} · {e("effect")}
                        </strong>
                        <Results candidate={left.data} />
                      </Flex>
                      <Flex vertical gap={8} className="min-w-0">
                        <strong>
                          {rightLabel} · {e("effect")}
                        </strong>
                        <Results
                          candidate={target}
                          expanded={active.expanded}
                          expand={() =>
                            setActive({ ...active, expanded: !active.expanded })
                          }
                        />
                      </Flex>
                    </div>
                  ) : (
                    <Results
                      candidate={target}
                      expanded={active.expanded}
                      expand={() =>
                        setActive({ ...active, expanded: !active.expanded })
                      }
                    />
                  )}
                  {!inspecting && <strong>{e("diff")}</strong>}
                  <Diff
                    changes={diff}
                    left={inspecting ? rev(leftId) : leftLabel}
                    right={inspecting ? rev(rightId) : rightLabel}
                    onInspect={
                      !inspecting && groups.size
                        ? (key) => {
                            if (groups.has(key)) openItem(key);
                          }
                        : undefined
                    }
                    caption={
                      inspecting
                        ? undefined
                        : (key, side) => {
                            const id = side === "left" ? leftId : rightId;
                            const a = resolveRevision(rows, id, key);
                            return (
                              " · " +
                              revision(a?.artifact_revision?.revision_no) +
                              (a && a.candidate_id !== id
                                ? " · " +
                                  e("from", {
                                    candidate: label(a.candidate_id),
                                  })
                                : "")
                            );
                          }
                    }
                  />
                  {inspecting && (
                    <>
                      <Space>
                        <strong>{e("validation")}</strong>
                        {rightId !== full.id && (
                          <Button
                            type="link"
                            onClick={() => {
                              remember();
                              showSource({
                                id: rightId,
                                left: 0,
                                expanded: false,
                              });
                            }}
                          >
                            {e("origin", { candidate: rightLabel })}
                            <ArrowRight size={14} />
                          </Button>
                        )}
                      </Space>
                    </>
                  )}
                </>
              )
            )}
          </Flex>
        </div>
      </div>
    </Drawer>
  );
}
function Results({
  candidate: c,
  expanded,
  expand,
}: {
  candidate: EvolutionCandidate;
  expanded?: boolean;
  expand?: () => void;
}) {
  const e = useEvolutionText();
  const cases = c.validation?.full ?? c.validation;
  return (
    <>
      <Verification
        validation={c.validation}
        reason={c.reason}
        candidateStatus={c.status}
      />
      {!!c.validation?.evidence?.length && (
        <Collapse
          size="small"
          items={[
            {
              key: "evidence",
              label: e("evidence"),
              children: <CaseEvidence rows={c.validation.evidence} />,
            },
          ]}
        />
      )}
      {expand && (cases?.improvements || cases?.regressions) && (
        <>
          <Button type="link" onClick={expand}>
            {e(expanded ? "hideCases" : "viewCases")}
          </Button>
          {expanded && (
            <div>
              <div>
                {e("improvements")} · {cases.improvements?.join(", ") || "—"}
              </div>
              <div>
                {e("regressions")} · {cases.regressions?.join(", ") || "—"}
              </div>
            </div>
          )}
        </>
      )}
    </>
  );
}
