// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import {
  createContext,
  useContext,
  useCallback,
  useEffect,
  useState,
  useRef,
  type ReactNode,
} from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ActionBarMorePrimitive, useAuiState } from "@assistant-ui/react";
import {
  App,
  Button,
  Card,
  Checkbox,
  Modal,
  Radio,
  Flex,
  Input,
  Switch,
  Tooltip,
  Space,
  Typography,
} from "antd";
import {
  CircleHelp,
  ThumbsUp,
  ThumbsDown,
  RefreshCw,
  MessageSquareText,
  FilePlus2,
  Activity,
  ScanSearch,
  Sparkles,
} from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useOptionalDiagnosis } from "@/hooks/evolution/diagnosis";
import { Button as IconButton } from "@/components/ui/button";
import { conversationService } from "@/services/conversationService";
import { evolutionService } from "@/services/evolutionService";
import type { ApiMessage, ApiConversationDetail } from "@/types/conversation";
import type { TaskRow, Source, OnlineRequest } from "@/types/evolution";
import { ConversationDetailContext } from "@/lib/conversationDetails";
import {
  feedbackPayload,
  verifiedReply,
  type ReplySnapshot,
} from "@/lib/evolution";
import {
  useEvolutionText,
  useEvolutionAccess,
  useEvolutionMutation,
  useEvolutionError,
  inProgress,
} from "@/hooks/evolution/useEvolution";
import { TraceImport } from "./TraceImport";
import { TaskButtons, TaskBadge, TaskView } from "./TaskView";
import { ReleaseInfo } from "./Evidence";

interface CurrentConversation {
  id?: number;
  scopeKey: string;
  detail?: ApiConversationDetail;
  tasks: TaskRow[];
  busy: boolean;
  error: boolean;
  refresh: () => void;
  refreshAfterSave: () => void;
}
const Current = createContext<CurrentConversation | undefined>(undefined);

export function EvolutionConversation({
  id,
  running,
  enabled,
  children,
}: {
  id?: number;
  running: boolean;
  enabled: boolean;
  children: ReactNode;
}) {
  const { scope } = useEvolutionAccess();
  const details = useContext(ConversationDetailContext);
  const read = !!id && enabled;
  const detail = useQuery({
    queryKey: ["evolution", ...scope, "conversation", id],
    queryFn: ({ client, queryKey }) => {
      if (!details) return conversationService.getById(String(id));
      // Share the history read. Later requests must observe completed runs and edits.
      const state = client.getQueryState(queryKey);
      return state?.dataUpdatedAt || state?.errorUpdatedAt
        ? details.refresh(String(id))
        : details.load(String(id));
    },
    enabled: read,
    retry: false,
    gcTime: 0,
    refetchOnWindowFocus: true,
  });
  const suggestions = useQuery({
    queryKey: ["evolution", ...scope, "suggestions", id],
    queryFn: () =>
      evolutionService.tasks({
        kind: "online",
        conversation_id: id,
        page_size: 100,
      }),
    enabled: read,
    retry: false,
    gcTime: 0,
    refetchOnWindowFocus: true,
    refetchInterval: (q) =>
      q.state.data?.items.some(inProgress) ? 4000 : false,
  });
  const previous = useRef(running);
  const fetchDetail = detail.refetch,
    fetchSuggestions = suggestions.refetch;
  // Trace archival can finish just after the chat stream or the feedback write.
  const refreshTimer = useRef<number>(undefined);
  const online = read && detail.data?.online_evolution_enabled;
  const refreshAfterSave = useCallback(() => {
    if (!online) return;
    window.clearTimeout(refreshTimer.current);
    refreshTimer.current = window.setTimeout(() => {
      void fetchSuggestions();
    }, 2000);
  }, [online, fetchSuggestions]);
  useEffect(
    () => () => window.clearTimeout(refreshTimer.current),
    [id, online]
  );
  useEffect(() => {
    if (read && previous.current && !running) {
      void fetchDetail();
      void fetchSuggestions();
      refreshAfterSave();
    }
    previous.current = running;
  }, [read, running, fetchDetail, fetchSuggestions, refreshAfterSave]);
  const value = enabled
    ? {
        id,
        scopeKey: JSON.stringify(scope),
        detail: detail.isError ? undefined : detail.data,
        tasks: suggestions.data?.items ?? [],
        error: detail.isError || suggestions.isError,
        busy: detail.isFetching,
        refreshAfterSave,
        refresh: () => {
          void fetchDetail();
          void fetchSuggestions();
        },
      }
    : undefined;
  return <Current.Provider value={value}>{children}</Current.Provider>;
}
export function EvolutionSwitch() {
  const current = useContext(Current);
  const e = useEvolutionText();
  const mutation = useEvolutionMutation(
    (arg: { id: number; enabled: boolean; epoch: number }) =>
      conversationService.setOnlineEvolution(arg.id, arg.enabled, arg.epoch)
  );
  if (!current) return null;
  const { id, detail } = current;
  return (
    <Space size={4}>
      <Tooltip title={!id ? e("createFirst") : undefined}>
        <label className="inline-flex shrink-0 items-center gap-1 whitespace-nowrap text-xs">
          <Switch
            size="small"
            className={!id ? "pointer-events-none" : undefined}
            aria-label={e("online")}
            disabled={!id || !detail || mutation.isPending || current.busy}
            loading={mutation.isPending}
            checked={!!detail?.online_evolution_enabled}
            onChange={(enabled) => {
              if (id && detail)
                mutation.mutate({
                  id,
                  enabled,
                  epoch: detail.online_evolution_epoch ?? 0,
                });
            }}
          />
          {e("online")}
          {!id && (
            <CircleHelp
              size={14}
              aria-label={e("createFirst")}
              className="cursor-help"
            />
          )}
        </label>
      </Tooltip>
      {id && (detail?.online_evolution_enabled || current.error) && (
        <Button
          type="text"
          aria-label={e("refreshSuggestions")}
          size="small"
          onClick={current.refresh}
          icon={<RefreshCw size={13} />}
        />
      )}
    </Space>
  );
}
interface Identity {
  messageId?: number;
  runId?: string;
  conversationId?: number;
  saved?: ReplySnapshot;
}
type RenderReplyBar = (feedback: ReactNode, more?: ReactNode) => ReactNode;

export function ReplyActions({ renderBar }: { renderBar: RenderReplyBar }) {
  const current = useContext(Current);
  const identity = useAuiState(
    (s) => s.message.metadata?.custom?.evolutionReply as Identity | undefined
  );
  const completed = useAuiState((s) => s.message.status?.type === "complete");
  if (
    !current ||
    !identity ||
    !completed ||
    (identity.conversationId &&
      current.id &&
      identity.conversationId !== current.id)
  )
    return renderBar(null);

  const reply =
    current.detail &&
    (!identity.saved || identity.conversationId === current.id)
      ? verifiedReply(current.detail.message ?? [], identity)
      : undefined;
  const source =
    current.id && reply
      ? {
          conversation_id: current.id,
          assistant_message_id: reply.message_id!,
          reply_revision: reply.reply_revision!,
          feedback_revision: reply.feedback_revision ?? 0,
        }
      : undefined;

  // Keep the action bar mounted while the persisted reply is being resolved.
  return (
    <Feedback
      key={JSON.stringify([
        current.scopeKey,
        current.id,
        identity.messageId,
        identity.runId,
        identity.saved?.reply_revision,
      ])}
      reply={reply}
      source={source}
      tasks={current.tasks}
      renderBar={renderBar}
    />
  );
}

// Completed candidates remain accessible. Pending suggestions belong to one feedback revision.
function replySuggestion(tasks: TaskRow[], source: Source) {
  const related = tasks.filter(
    ({ source_summary: s }) =>
      s?.conversation_id === source.conversation_id &&
      s.assistant_message_id === source.assistant_message_id &&
      s.reply_revision === source.reply_revision
  );
  const latest = related.find(
    (task) =>
      task.source_summary?.feedback_revision === source.feedback_revision
  );
  if (
    latest &&
    (latest.trigger === "manual" ||
      !["NO_IMPROVEMENT", "FAILED"].includes(latest.status)) &&
    latest.status !== "CANCELLED"
  )
    return latest;
  return (
    related.find((task) =>
      ["VALIDATED", "APPROVED", "PUBLISHED"].includes(
        task.candidate_status ?? ""
      )
    ) ??
    related.find(
      (task) => task.candidate_status === "DRAFT" && task.display_candidate_id
    )
  );
}

function RequestDialog({
  source,
  reply,
  close,
  initial,
}: {
  source: Source;
  reply?: ApiMessage;
  close: () => void;
  initial: string;
}) {
  const e = useEvolutionText();
  const [objective, setObjective] = useState(initial);
  const [action, setAction] = useState<OnlineRequest["action"]>("suggest");
  const [script, setScript] = useState(false);
  const [id, setId] = useState(() => crypto.randomUUID());
  const submit = useEvolutionMutation(evolutionService.requestOnce, close);
  const text =
    typeof reply?.message === "string"
      ? reply.message
      : reply?.message
          .filter((m) => m.type === "answer" || m.type === "final_answer")
          .map((m) => m.content)
          .join("");
  return (
    <Modal
      open
      title={e("requestOnce")}
      onCancel={close}
      okText={e("confirmOnce")}
      cancelText={e("cancel")}
      confirmLoading={submit.isPending}
      okButtonProps={{ disabled: !objective.trim() }}
      onOk={() =>
        submit.mutate({
          source,
          objective: objective.trim(),
          request_id: id,
          action,
          include_script: action === "draft_skill" && script,
        })
      }
    >
      <Flex vertical gap={12}>
        <Typography.Text type="secondary">{e("onceHint")}</Typography.Text>
        <Typography.Paragraph ellipsis={{ rows: 3, expandable: true }}>
          #{source.assistant_message_id} · {text}
        </Typography.Paragraph>
        <Input.TextArea
          autoFocus
          value={objective}
          placeholder={e("requestGoal")}
          maxLength={2000}
          autoSize={{ minRows: 3, maxRows: 7 }}
          onChange={(event) => {
            setObjective(event.target.value);
            setId(crypto.randomUUID());
          }}
        />
        <Radio.Group
          value={action}
          onChange={(event) => {
            setAction(event.target.value);
            setId(crypto.randomUUID());
          }}
          options={[
            { value: "suggest", label: e("suggestFirst") },
            { value: "draft_skill", label: e("confirmedDraft") },
          ]}
        />
        {action === "draft_skill" && (
          <Checkbox
            checked={script}
            onChange={(event) => {
              setScript(event.target.checked);
              setId(crypto.randomUUID());
            }}
          >
            {e("includeScript")}
          </Checkbox>
        )}
      </Flex>
    </Modal>
  );
}

export function Feedback({
  reply: original,
  source: reference,
  tasks,
  renderBar = (actions) => actions,
}: {
  renderBar?: RenderReplyBar;
  reply?: ReplySnapshot | ApiMessage;
  source?: Source;
  tasks: TaskRow[];
}) {
  const e = useEvolutionText();
  const access = useEvolutionAccess();
  const router = useRouter();
  const diagnosis = useOptionalDiagnosis();
  const cache = useQueryClient();
  const { message } = App.useApp();
  const failure = useEvolutionError();
  const [saved, setSaved] = useState<ReplySnapshot>();
  const reply =
    original &&
    saved &&
    saved.message_id === original.message_id &&
    saved.reply_revision === original.reply_revision &&
    saved.source_run_id === original.source_run_id &&
    (saved.feedback_revision ?? 0) > (original.feedback_revision ?? 0)
      ? saved
      : original;
  const source =
    reference && reply
      ? {
          ...reference,
          feedback_revision:
            reply.feedback_revision ?? reference.feedback_revision,
        }
      : undefined;
  const [editing, edit] = useState(false);
  const [comment, setComment] = useState(reply?.comment || "");
  const [review, showReview] = useState(false);
  const [request, showRequest] = useState(false);
  const [artifact, showArtifact] = useState<number>();
  const current = useContext(Current);
  const t = source && replySuggestion(tasks, source);
  const previousCandidate =
    t && t.source_summary?.feedback_revision !== source?.feedback_revision;
  const save = useMutation({
    mutationFn: conversationService.updateOpinion,
    retry: false,
    onError: (error) => message.error(failure(error)),
    onSuccess: (_, payload) => {
      if (!reply || !source) return;
      const nextComment = payload.opinion ? (payload.comment ?? null) : null;
      if (
        (reply.opinion_flag ?? null) === payload.opinion &&
        (reply.comment ?? null) === nextComment
      )
        return;
      // The server compares both revisions under the message lock and keeps the legacy boolean response.
      setSaved({
        ...reply,
        opinion_flag: payload.opinion,
        comment: nextComment,
        feedback_revision: source.feedback_revision + 1,
      });
      current?.refreshAfterSave();
      for (const key of ["trajectory-records", "trajectory-conversation"]) {
        void cache.invalidateQueries({ queryKey: [key], refetchType: "none" });
      }
    },
  });
  const opinion = reply?.opinion_flag;
  const toggle = (value: "Y" | "N") => {
    if (!reply || !source) return;
    const next = opinion === value ? null : value;
    save.mutate(feedbackPayload(reply, next), {
      onSuccess: () => {
        edit(next === "N");
        setComment("");
      },
    });
  };
  const messages = current?.detail?.message ?? [];
  const index = messages.findIndex(
    (m) => m.message_id === source?.assistant_message_id
  );
  const next = index < 0 ? undefined : messages[index + 1];
  const goal =
    next?.role === "user" &&
    typeof next.message === "string" &&
    /(?:发起演进|改进上[一条个]+回复|将上.*保存为技能|improve (?:this|the last) (?:reply|response))/i.test(
      next.message
    )
      ? next.message.slice(0, 2000)
      : "";
  const controls = (
    <>
      {reply?.source_run_id && source && (
        <Tooltip title={e("requestOnce")}>
          <IconButton
            aria-label={e("requestOnce")}
            variant="ghost"
            size="icon"
            className="size-9"
            onClick={() => showRequest(true)}
          >
            <Sparkles />
          </IconButton>
        </Tooltip>
      )}
      {(["Y", "N"] as const).map((key) => {
        const label = e(key === "Y" ? "like" : "dislike");
        return (
          <Tooltip key={key} title={label}>
            <IconButton
              aria-label={label}
              aria-pressed={opinion === key}
              variant="ghost"
              size="icon"
              className="size-9 aria-pressed:bg-accent aria-pressed:text-primary"
              disabled={!source || save.isPending}
              onClick={() => toggle(key)}
            >
              {key === "Y" ? <ThumbsUp /> : <ThumbsDown />}
            </IconButton>
          </Tooltip>
        );
      })}
      <Tooltip title={e(opinion ? "feedback" : "rateBeforeFeedback")}>
        <IconButton
          aria-label={e("feedback")}
          variant="ghost"
          size="icon"
          className="size-9"
          disabled={!source || !opinion || save.isPending}
          onClick={() => {
            setComment(reply?.comment || "");
            edit(true);
          }}
        >
          <MessageSquareText />
        </IconButton>
      </Tooltip>
    </>
  );
  const itemClass =
    "flex cursor-pointer items-center gap-2 rounded-lg px-2.5 py-1.5 text-sm outline-none hover:bg-accent focus:bg-accent data-[disabled]:opacity-50";
  const conversion = access.observe && reply && source && (
    <>
      <ActionBarMorePrimitive.Item
        className={itemClass}
        disabled={!reply.source_run_id}
        onSelect={() =>
          router.push(
            "/observability?conversation_id=" +
              source.conversation_id +
              "&assistant_message_id=" +
              source.assistant_message_id +
              "&reply_revision=" +
              source.reply_revision
          )
        }
      >
        <Activity className="size-4" />
        {e("viewReplyTrace")}
        {!reply.source_run_id && <span>{e("noTrace")}</span>}
      </ActionBarMorePrimitive.Item>
      {access.evaluation && diagnosis && (
        <ActionBarMorePrimitive.Item
          className={itemClass}
          disabled={!reply.source_run_id}
          onSelect={() => {
            diagnosis.select([source]);
            router.push("/evaluation?tab=diagnosis");
          }}
        >
          <ScanSearch className="size-4" />
          {e("diagnosis.title")}
        </ActionBarMorePrimitive.Item>
      )}
      {access.evaluation && (
        <ActionBarMorePrimitive.Item
          className={itemClass}
          disabled={!reply.source_run_id}
          onSelect={() => showReview(true)}
        >
          <FilePlus2 className="size-4" />
          {e("convert")}
        </ActionBarMorePrimitive.Item>
      )}
    </>
  );

  return (
    <>
      {renderBar(controls, conversion)}
      {goal && !t && (
        <Button type="link" onClick={() => showRequest(true)}>
          {e("confirmGoal")}
        </Button>
      )}
      {request && source && reply && (
        <RequestDialog
          key={[
            source.assistant_message_id,
            source.reply_revision,
            source.feedback_revision,
          ].join(":")}
          source={source}
          reply={
            messages[index]?.reply_revision === source.reply_revision
              ? messages[index]
              : undefined
          }
          initial={goal}
          close={() => showRequest(false)}
        />
      )}
      {reply && (t || (opinion && (editing || reply.comment))) && (
        <Flex vertical gap={8} className="ml-2 mt-7">
          {editing && opinion ? (
            <Flex gap={8} align="center">
              <Input.TextArea
                autoFocus
                autoSize={{ minRows: 1, maxRows: 5 }}
                placeholder={e("commentHint")}
                value={comment}
                onChange={(ev) => setComment(ev.target.value)}
              />
              <Button size="small" onClick={() => edit(false)}>
                {e("skip")}
              </Button>
              <Button
                type="primary"
                size="small"
                loading={save.isPending}
                onClick={() =>
                  save.mutate(feedbackPayload(reply, opinion, comment), {
                    onSuccess: () => edit(false),
                  })
                }
              >
                {e("save")}
              </Button>
            </Flex>
          ) : opinion && reply.comment ? (
            <Typography.Text type="secondary">{reply.comment}</Typography.Text>
          ) : null}
          {t && (
            <Card
              key={t.task_id}
              size="small"
              title={e(
                previousCandidate
                  ? "previousCandidate"
                  : t.trigger === "manual"
                    ? "requestResult"
                    : "suggestion"
              )}
              extra={<TaskBadge task={t} />}
            >
              <Flex vertical gap={8}>
                <strong>
                  {previousCandidate ? t.title : t.suggestion?.title || t.title}
                </strong>
                {!previousCandidate && t.suggestion?.summary && (
                  <span>{t.suggestion.summary}</span>
                )}
                {!previousCandidate && t.stop_reason && (
                  <span>{e(t.stop_reason)}</span>
                )}
                {!previousCandidate && !!t.suggestion?.requirements && (
                  <span>{String(t.suggestion.requirements)}</span>
                )}
                <ReleaseInfo release={t.release} source={t.source_summary} />
                <Space wrap>
                  {!previousCandidate && <TaskButtons task={t} />}
                  {access.center && !t.source_summary?.workbench_version ? (
                    <Link
                      href={"/evolution/" + t.task_id}
                      target="_blank"
                      rel="noopener noreferrer"
                    >
                      {e(t.display_candidate_id ? "suggestionReady" : "see")}
                    </Link>
                  ) : t.display_candidate_id ? (
                    <Button onClick={() => showArtifact(t.task_id)}>
                      {e("suggestionReady")}
                    </Button>
                  ) : null}
                </Space>
              </Flex>
            </Card>
          )}
        </Flex>
      )}
      {artifact && (
        <Modal
          open
          width={1040}
          footer={null}
          onCancel={() => showArtifact(undefined)}
        >
          <TaskView id={artifact} />
        </Modal>
      )}
      {review && source && (
        <TraceImport sources={[source]} onClose={() => showReview(false)} />
      )}
    </>
  );
}
