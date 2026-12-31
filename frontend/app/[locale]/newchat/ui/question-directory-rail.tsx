// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import { useCallback, useEffect, useLayoutEffect, useRef, useState, type FC, type ReactNode } from "react";
import { ChevronUp } from "lucide-react";
import { Tooltip as TooltipPrimitive } from "radix-ui";
import { useTranslation } from "react-i18next";
import {
  Tooltip,
  TooltipContent,
  TooltipProvider,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import { cn } from "@/lib/utils";
import type { QuestionDirectoryEntry } from "../utils/question-directory";

export interface QuestionDirectoryRailProps {
  questions: QuestionDirectoryEntry[];
  onJump: (messageId: string) => void;
  activeMessageId?: string | null;
  className?: string;
  paging?: {
    canLoad: boolean;
    busy: boolean;
    failed: boolean;
    load: () => void;
  };
  renderReply?: (question: QuestionDirectoryEntry) => ReactNode;
}

/** Compact, persistent navigation in the conversation's reserved left gutter. */
export const QuestionDirectoryRail: FC<QuestionDirectoryRailProps> = ({
  questions,
  onJump,
  activeMessageId,
  className,
  paging,
  renderReply,
}) => {
  const { t, i18n } = useTranslation();
  const listRef = useRef<HTMLDivElement>(null);
  const anchor = useRef<{ top: number; height: number } | null>(null);
  const previousTop = useRef(0);
  const pointer = useRef<{ x: number; y: number } | null>(null);
  const suppressHover = useRef(false);
  const [previewKey, setPreviewKey] = useState<string | null>(null);
  const [overflow, setOverflow] = useState({ above: false, below: false });
  const hasDirectory = questions.length > 0 || Boolean(paging?.failed);
  const firstQuestion = questions[0]?.key;
  const previousFirstQuestion = useRef(firstQuestion);
  const activeIndex = questions.findIndex((question) => question.messageId === activeMessageId);

  const updateOverflow = useCallback((list: HTMLDivElement) => {
    const above = list.scrollTop > 1;
    const below = list.scrollHeight - list.clientHeight - list.scrollTop > 1;
    setOverflow((current) =>
      current.above === above && current.below === below ? current : { above, below }
    );
  }, []);

  useLayoutEffect(() => {
    const list = listRef.current;
    const prepended = firstQuestion !== previousFirstQuestion.current;
    previousFirstQuestion.current = firstQuestion;
    if (!list) return;
    // Preserve the reader's position when they page the rail itself.
    if (prepended && anchor.current) {
      list.scrollTop = anchor.current.top + list.scrollHeight - anchor.current.height;
      anchor.current = null;
    } else {
      const current = list.querySelector<HTMLButtonElement>('[aria-current="location"]');
      if (current) {
        // Scroll only the rail, never the surrounding chat or page.
        const top = current.offsetTop;
        if (top < list.scrollTop) list.scrollTop = top;
        else if (top + current.offsetHeight > list.scrollTop + list.clientHeight) {
          list.scrollTop = top + current.offsetHeight - list.clientHeight;
        }
      }
    }
    previousTop.current = list.scrollTop;
    updateOverflow(list);
  }, [activeMessageId, activeIndex, firstQuestion, paging?.canLoad, questions.length, updateOverflow]);

  useEffect(() => {
    const list = listRef.current;
    if (!hasDirectory || !list) return;
    const observer = new ResizeObserver(() => updateOverflow(list));
    observer.observe(list);
    return () => observer.disconnect();
  }, [hasDirectory, updateOverflow]);

  useEffect(() => {
    if (!paging?.busy) anchor.current = null;
  }, [paging?.busy]);

  if (!hasDirectory) return null;

  const loadOlder = () => {
    const list = listRef.current;
    if (!paging?.canLoad || paging.busy || !list || anchor.current) return;
    anchor.current = { top: list.scrollTop, height: list.scrollHeight };
    paging.load();
  };

  const dismissPreviewForScroll = () => {
    suppressHover.current = true;
    setPreviewKey(null);
  };

  return (
    <nav
      aria-label={t("chat.questions.title")}
      className={cn(
        "pointer-events-none absolute bottom-24 left-0 top-14 z-20 flex w-12 flex-col items-center justify-center",
        className
      )}
    >
      {/* Display-only previews must not block adjacent ticks with hover grace areas. */}
      <TooltipProvider delayDuration={150} disableHoverableContent>
        <div
          ref={listRef}
          data-slot="question-directory-scroll"
          onWheelCapture={(event) => {
            pointer.current = { x: event.clientX, y: event.clientY };
            dismissPreviewForScroll();
          }}
          onTouchMoveCapture={dismissPreviewForScroll}
          onPointerMoveCapture={(event) => {
            if (event.pointerType === "touch") return;
            const { clientX: x, clientY: y } = event;
            // Scrolling can move a tick under a stationary pointer.
            if (pointer.current?.x !== x || pointer.current?.y !== y) {
              suppressHover.current = false;
              pointer.current = { x, y };
            }
          }}
          onScroll={(event) => {
            const top = event.currentTarget.scrollTop;
            if (top < previousTop.current && top <= 24 && !paging?.failed) {
              loadOlder();
            }
            previousTop.current = top;
            updateOverflow(event.currentTarget);
          }}
          className="relative pointer-events-auto flex min-h-0 max-h-[min(100%,600px)] w-full flex-col items-start overflow-y-auto overscroll-contain [scrollbar-width:none] [&::-webkit-scrollbar]:hidden"
          style={{
            maskImage: overflow.above || overflow.below
              ? `linear-gradient(to bottom, transparent, black ${overflow.above ? 12 : 0}px, black calc(100% - ${overflow.below ? 12 : 0}px), transparent)`
              : undefined,
          }}
        >
          {paging?.canLoad && (
            <button
              type="button"
              className="flex h-7 w-8 shrink-0 items-center justify-center rounded-sm text-muted-foreground hover:bg-accent focus-visible:ring-1"
              aria-label={t(paging.failed ? "chat.questions.retry" : "chat.questions.loadEarlier")}
              title={t(paging.failed ? "chat.questions.retry" : "chat.questions.loadEarlier")}
              disabled={paging.busy}
              onClick={loadOlder}
            >
              <ChevronUp size={14} aria-hidden />
            </button>
          )}
          {questions.map((question) => {
            const active = question.messageId === activeMessageId;
            const previewOpen = previewKey === question.key;
            return (
              <Tooltip
                key={question.key}
                open={previewOpen}
                onOpenChange={(open) => {
                  if (open) {
                    if (!suppressHover.current) setPreviewKey(question.key);
                  } else {
                    setPreviewKey((current) => (current === question.key ? null : current));
                  }
                }}
              >
                <TooltipTrigger
                  asChild
                  onPointerMove={(event) => {
                    if (suppressHover.current) event.preventDefault();
                  }}
                  onFocus={() => {
                    suppressHover.current = false;
                  }}
                >
                  <button
                    type="button"
                    aria-label={question.index
                      ? t("chat.questions.jump", { index: question.index })
                      : t("chat.questions.jumpTo", { summary: question.summary })}
                    aria-current={active ? "location" : undefined}
                    onClick={() => onJump(question.messageId)}
                    className="group/tick relative flex h-[15px] min-h-[15px] w-8 shrink-0 items-center justify-center rounded-sm outline-none focus-visible:bg-accent focus-visible:ring-1 focus-visible:ring-inset focus-visible:ring-ring [@media(pointer:coarse)]:h-7 [@media(pointer:coarse)]:min-h-7"
                  >
                    <span
                      aria-hidden
                      className={cn(
                        "h-[3px] w-[9px] transition-colors group-hover/tick:bg-foreground/60 group-focus-visible/tick:bg-foreground/60",
                        active ? "bg-foreground/60" : "bg-foreground/20"
                      )}
                    />
                    {active && (
                      <span
                        aria-hidden
                        data-slot="question-rail-current-dot"
                        className="absolute left-[23px] size-[3px] rounded-full bg-foreground/60"
                      />
                    )}
                  </button>
                </TooltipTrigger>
                {previewOpen && (
                  <TooltipPrimitive.Portal>
                    <TooltipContent
                      side="right"
                      sideOffset={8}
                      collisionPadding={12}
                      className="pointer-events-none w-72 max-w-[calc(100vw-4rem)] rounded-xl p-3 shadow-lg"
                    >
                      <div className="mb-1 text-[11px] text-muted-foreground">
                        {question.createdAt != null
                          ? new Intl.DateTimeFormat(i18n?.language, {
                              dateStyle: "medium", timeStyle: "short",
                            }).format(question.createdAt)
                          : question.index ? `Q${question.index}` : null}
                      </div>
                      <p className="line-clamp-4 whitespace-pre-wrap break-words text-sm font-medium">
                        {question.fullText}
                      </p>
                      <div className="my-2 h-px bg-border" />
                      <p className="line-clamp-5 whitespace-pre-wrap break-words text-xs text-muted-foreground">
                        {question.replyText || renderReply?.(question) || t("chat.questions.noReply")}
                      </p>
                    </TooltipContent>
                  </TooltipPrimitive.Portal>
                )}
              </Tooltip>
            );
          })}
        </div>
      </TooltipProvider>
    </nav>
  );
};
