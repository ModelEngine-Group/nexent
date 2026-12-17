// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import { PlanReview } from "@/components/interaction/plan-review";
import { useState, useSyncExternalStore } from "react";
import {
  formatPlanFollowup,
  matchReviewPlan,
  preparePlanAnswers,
  reviewAnswers,
} from "@/lib/planning";
import { useAui, useAuiState } from "@assistant-ui/react";
import { useTranslation } from "react-i18next";
import { ClarificationCard } from "@/components/interaction/clarification-card";
import {
  formatClarificationQuery,
  parseClarification,
  toCardQuestions,
} from "@/lib/clarification";
import type {
  ClarificationAnswer,
  ClarificationMessageData,
} from "@/types/clarification";
import { ordinarySendError, protectOrdinarySend } from "../utils/ordinary-send";
import { getConversationResourceLimitMessage } from "@/const/errorMessageI18n";
import { useCreationModeConfirmationContext } from "@/components/interaction/creation-mode-context";
import { parseCreationModeForm, selectCreationMode } from "@/lib/creationMode";

function subscribeToPlanCancellation(onChange: () => void) {
  window.addEventListener("storage", onChange);
  window.addEventListener("plan-review-cancelled", onChange);
  return () => {
    window.removeEventListener("storage", onChange);
    window.removeEventListener("plan-review-cancelled", onChange);
  };
}

export function ClarificationMessageCard({
  data,
  readOnly = false,
}: {
  data: unknown;
  readOnly?: boolean;
}) {
  const [cancelledKey, setCancelledKey] = useState<string | null>(null);
  const aui = useAui();
  const runtime = aui.threads().__internal_getAssistantRuntime?.();
  const { t, i18n } = useTranslation();
  const creationController = useCreationModeConfirmationContext();
  const messageId = useAuiState((state) => state.message.id);
  const threadId = useAuiState((state) => state.threads.mainThreadId);
  const isLast = useAuiState(
    (state) => state.thread.messages.at(-1)?.id === state.message.id
  );
  const isRunning = useAuiState((state) => state.thread.isRunning);
  const disabled = useAuiState((state) => state.thread.isDisabled);
  const complete = useAuiState(
    (state) => state.message.status?.type === "complete"
  );
  const payload = data as ClarificationMessageData | undefined;
  const form = parseClarification(payload?.form);
  const review = form ? matchReviewPlan(form, payload?.plan) : null;
  const draftKey = review
    ? `plan:${threadId}:${messageId}:${payload?.unitIndex}`
    : undefined;
  // Plan identity survives a runtime's local thread ID changing after reload.
  const cancelKey = review
    ? `plan:cancelled:${review.planId}:${payload?.unitIndex}`
    : null;
  const storedCancellation = useSyncExternalStore(
    subscribeToPlanCancellation,
    () => {
      try {
        return !!cancelKey && sessionStorage.getItem(cancelKey) === "1";
      } catch {
        return false;
      }
    },
    () => false
  );
  if (!form || !runtime) return null;
  const creation = creationController && parseCreationModeForm(form);
  const submit = async (answers: ClarificationAnswer[]) => {
    const thread = runtime.threads.getById(threadId);
    if (
      readOnly ||
      runtime.threads.getState().mainThreadId !== threadId ||
      thread.getState().isDisabled ||
      thread.getState().isRunning ||
      thread.getState().messages.at(-1)?.id !== messageId ||
      !complete ||
      payload?.completed === false ||
      payload?.submitted === true
    ) {
      throw new Error(t("chat.clarification.unavailable"));
    }
    let enablePlan: boolean | undefined;
    let planFollowup: string | undefined;
    if (review) {
      try {
        const prepared = preparePlanAnswers(review, answers);
        answers = prepared.answers;
        enablePlan = prepared.enablePlan;
        planFollowup = formatPlanFollowup(
          review,
          prepared.action,
          answers,
          (key) => String(t(key))
        );
      } catch {
        throw new Error(t("chat.planReview.invalid"));
      }
    }
    const clarificationQuery = formatClarificationQuery(
      form,
      answers,
      i18n.language
    );
    const query = planFollowup ?? clarificationQuery;
    if (creation && selectCreationMode(form, answers)) {
      const messages = thread.getState().messages;
      const sourceIndex = messages.findIndex(
        (message) => message.id === messageId
      );
      const source = messages
        .slice(0, sourceIndex)
        .findLast((message) => message.role === "user");
      await creationController!.confirm({
        threadId,
        messageId,
        originalRequest:
          source?.content
            .filter((part) => part.type === "text")
            .map((part) => part.text)
            .join("\n") ?? "",
        response: {
          schema_version: 1,
          form,
          unit_index: payload?.unitIndex ?? null,
          answers,
        },
      });
      return;
    }
    await new Promise<void>((resolve, reject) => {
      const feedback = protectOrdinarySend(thread, {
        restoreDraft: false,
        onStarted: resolve,
        onRejected: (error) =>
          reject(
            new Error(
              ordinarySendError(error, i18n.language, (value) =>
                getConversationResourceLimitMessage(value, t)
              )
            )
          ),
      });
      const config = thread.composer.getState().runConfig;
      thread.append({
        role: "user",
        content: [{ type: "text", text: query }],
        metadata: {
          custom: {
            clarificationResponse: {
              schema_version: 1,
              form,
              unit_index: payload?.unitIndex ?? null,
              answers,
            },
          },
        },
        runConfig: {
          ...config,
          custom: {
            ...config.custom,
            ...feedback,
            ...(enablePlan !== undefined ? { enablePlan } : {}),
            // Clarification answers are their own message: reply annotations
            // stay pending on the composer and must not ride this run.
            messageAnnotations: undefined,
          },
        },
      });
    });
  };
  if (
    cancelKey &&
    (cancelledKey === cancelKey || storedCancellation) &&
    !payload?.submitted
  )
    return <p role="status">{t("chat.planReview.cancelled")}</p>;
  return (
    <div className="space-y-3">
      {review && <PlanReview plan={review} />}
      <ClarificationCard
        key={`${messageId}:${payload?.unitIndex}:${payload?.submitted === true}`}
        dataSlot="clarification-message"
        title={t(
          review
            ? "chat.planReview.title"
            : creation
              ? "workbench.creationConfirmation.title"
              : "chat.clarification.title"
        )}
        description={t(
          review
            ? "chat.planReview.description"
            : creation
              ? "workbench.creationConfirmation.description"
              : "chat.clarification.description"
        )}
        questions={toCardQuestions(form.questions).map((question) => ({
          ...question,
          options: question.options?.map((option) => ({
            ...option,
            disabled:
              !!creation &&
              (option.id === "agent_create"
                ? !creationController!.canCreateAgent
                : option.id === "skill_create"
                  ? !creationController!.canCreateSkill
                  : false),
          })),
        }))}
        initialAnswers={
          payload?.answers ?? (review ? reviewAnswers(review) : undefined)
        }
        draftKey={draftKey}
        onCancel={
          review && !readOnly && isLast && complete && !disabled
            ? () => {
                try {
                  if (draftKey) sessionStorage.removeItem(draftKey);
                  if (cancelKey) sessionStorage.setItem(cancelKey, "1");
                  window.dispatchEvent(new Event("plan-review-cancelled"));
                } catch {
                  // Cancellation must remain available without browser storage.
                }
                setCancelledKey(cancelKey);
              }
            : undefined
        }
        cancelLabel={t("common.cancel")}
        submitted={payload?.submitted}
        readOnly={
          readOnly ||
          disabled ||
          !isLast ||
          payload?.completed === false ||
          (!isRunning && !complete)
        }
        submitDisabled={isRunning || !complete}
        otherLabel={t("chat.clarification.other")}
        submitLabel={t("chat.clarification.submit")}
        submittedLabel={t("chat.clarification.submitted")}
        footerHint={t(
          !isLast
            ? "chat.clarification.history"
            : isRunning
              ? "chat.clarification.saving"
              : creation
                ? "workbench.creationConfirmation.hint"
                : "chat.clarification.hint"
        )}
        onSubmit={submit}
      />
    </div>
  );
}
