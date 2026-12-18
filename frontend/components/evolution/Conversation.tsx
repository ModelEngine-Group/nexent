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
import { useQuery } from "@tanstack/react-query";
import { ActionBarMorePrimitive, useAuiState } from "@assistant-ui/react";
import {
  Button,
  Card,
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
} from "lucide-react";
import Link from "next/link";
import { Button as IconButton } from "@/components/ui/button";
import { conversationService } from "@/services/conversationService";
import { evolutionService } from "@/services/evolutionService";
import type { ApiMessage, ApiConversationDetail } from "@/types/conversation";
import type { TaskRow, Source } from "@/types/evolution";
import { ConversationDetailContext } from "@/lib/conversationDetails";
import { feedbackPayload, verifiedReply } from "@/lib/evolution";
import {
  useEvolutionText,
  useEvolutionAccess,
  useEvolutionMutation,
  inProgress,
} from "@/hooks/evolution/useEvolution";
import { TraceImport } from "./TraceImport";
import { TaskButtons, TaskBadge } from "./TaskView";
import { ReleaseInfo } from "./Evidence";
import { Artifacts } from "./Artifacts";

interface CurrentConversation {
  id?: number;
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
        detail: detail.data,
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

  const reply = verifiedReply(current.detail?.message ?? [], identity);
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
      key={[identity.conversationId, identity.messageId, identity.runId].join(
        ":"
      )}
      reply={reply}
      source={source}
      tasks={current.tasks}
      renderBar={renderBar}
    />
  );
}

// The server returns newest tasks first. Keep an actionable result when a later
// feedback-only analysis yields no new suggestion for the same reply.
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
    latest.status !== "NO_IMPROVEMENT" &&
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
      (task) =>
        task.status === "WAITING_CONFIRMATION" ||
        task.candidate_status === "DRAFT" ||
        inProgress(task)
    )
  );
}

export function Feedback({
  reply,
  source,
  tasks,
  renderBar = (actions) => actions,
}: {
  renderBar?: RenderReplyBar;
  reply?: ApiMessage;
  source?: Source;
  tasks: TaskRow[];
}) {
  const e = useEvolutionText();
  const access = useEvolutionAccess();
  const [editing, edit] = useState(false);
  const [comment, setComment] = useState(reply?.comment || "");
  const [review, showReview] = useState(false);
  const [artifact, showArtifact] = useState<number>();
  const current = useContext(Current);
  const t = source && replySuggestion(tasks, source);
  const save = useEvolutionMutation(
    conversationService.updateOpinion,
    current?.refreshAfterSave,
    ["trajectory-records", "trajectory-conversation"]
  );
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
  const controls = (
    <>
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
  const conversion = access.evaluation && access.observe && reply && source && (
    <ActionBarMorePrimitive.Item
      className="flex cursor-pointer items-center gap-2 rounded-lg px-2.5 py-1.5 text-sm outline-none hover:bg-accent focus:bg-accent data-[disabled]:opacity-50"
      disabled={!reply.source_run_id}
      onSelect={() => showReview(true)}
    >
      <FilePlus2 className="size-4" />
      {e("convert")}
      {!reply.source_run_id && <span>{e("noTrace")}</span>}
    </ActionBarMorePrimitive.Item>
  );

  return (
    <>
      {renderBar(controls, conversion)}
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
              title={e("suggestion")}
              extra={<TaskBadge task={t} />}
            >
              <Flex vertical gap={8}>
                <strong>{t.suggestion?.title || t.title}</strong>
                {t.suggestion?.summary && <span>{t.suggestion.summary}</span>}
                {t.stop_reason && <span>{e(t.stop_reason)}</span>}
                {!!t.suggestion?.requirements && (
                  <span>{String(t.suggestion.requirements)}</span>
                )}
                <ReleaseInfo release={t.release} source={t.source_summary} />
                <Space wrap>
                  <TaskButtons task={t} />
                  {!!t.display_candidate_id && (
                    <Button onClick={() => showArtifact(t.task_id)}>
                      {e("suggestionReady")}
                    </Button>
                  )}
                  {access.center && (
                    <Link href={"/evolution/" + t.task_id}>{e("see")}</Link>
                  )}
                </Space>
              </Flex>
            </Card>
          )}
        </Flex>
      )}
      {artifact && (
        <Artifacts id={artifact} onClose={() => showArtifact(undefined)} />
      )}
      {review && source && (
        <TraceImport sources={[source]} onClose={() => showReview(false)} />
      )}
    </>
  );
}
