// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import { useState } from "react";
import { App, Button, Input, Tooltip } from "antd";
import { Maximize, Minimize, Pencil } from "lucide-react";
import { useTranslation } from "react-i18next";

import { cn } from "@/lib/utils";

export interface InlineTextEditProps {
  /** Current display value shown in read mode. */
  value: string;
  /** Persist the edited value; rejection keeps the draft and surfaces the error. */
  onSave: (value: string) => Promise<void>;
  /** Whether an edit entry is offered at all (permission). */
  editable?: boolean;
  /** Whether editing is temporarily blocked (e.g. tool not yet persisted). */
  disabled?: boolean;
  /** Tooltip explaining why editing is disabled. */
  disabledReason?: string;
  /** Maximum input length enforced by the contract. */
  maxLength?: number;
  /** Render a multi-line editor (description) instead of a single line (name). */
  multiline?: boolean;
  /** Truncate read-mode text beyond this length and offer expand/collapse. */
  collapseLength?: number;
  /** Placeholder shown when the value is empty. */
  placeholder?: string;
  /** Accessible label for the input and edit entry. */
  ariaLabel?: string;
  className?: string;
}

/**
 * Common inline text editor: click the text or pencil to edit, focus prefills
 * the current value, Save/Cancel commit or discard, Escape discards, and
 * submitting disables duplicate submission. Presentation and interaction only;
 * the caller owns persistence and refresh.
 */
export function InlineTextEdit({
  value,
  onSave,
  editable = false,
  disabled = false,
  disabledReason,
  maxLength,
  multiline = false,
  collapseLength,
  placeholder,
  ariaLabel,
  className,
}: InlineTextEditProps) {
  const { t } = useTranslation("common");
  const { message } = App.useApp();
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState(value);
  const [submitting, setSubmitting] = useState(false);
  const [expanded, setExpanded] = useState(false);

  const enterEdit = () => {
    if (!editable || disabled || submitting) return;
    setDraft(value);
    setEditing(true);
  };

  const cancel = () => {
    if (submitting) return;
    setEditing(false);
    setDraft(value);
  };

  const save = async () => {
    if (submitting) return;
    setSubmitting(true);
    try {
      await onSave(draft);
      setEditing(false);
    } catch (error) {
      message.error(
        error instanceof Error && error.message
          ? error.message
          : t("toolDescription.saveFailed")
      );
    } finally {
      setSubmitting(false);
    }
  };

  if (editing) {
    const sharedProps = {
      autoFocus: true,
      value: draft,
      maxLength,
      disabled: submitting,
      "aria-label": ariaLabel,
      onChange: (
        event: React.ChangeEvent<HTMLInputElement | HTMLTextAreaElement>
      ) => setDraft(event.target.value),
      onKeyDown: (event: React.KeyboardEvent) => {
        if (event.key === "Escape") {
          event.preventDefault();
          event.stopPropagation();
          cancel();
        }
      },
    };
    return (
      <div className={cn("flex flex-col gap-1", className)}>
        {multiline ? (
          <Input.TextArea
            {...sharedProps}
            autoSize={{ minRows: 2, maxRows: 6 }}
          />
        ) : (
          <Input
            {...sharedProps}
            onPressEnter={(event) => {
              event.preventDefault();
              void save();
            }}
          />
        )}
        <div className="flex items-center gap-1">
          <Button
            type="primary"
            size="small"
            loading={submitting}
            onClick={() => void save()}
          >
            {t("common.save")}
          </Button>
          <Button size="small" disabled={submitting} onClick={cancel}>
            {t("common.cancel")}
          </Button>
        </div>
      </div>
    );
  }

  const canEdit = editable && !disabled;
  const collapsible =
    collapseLength !== undefined && value.length > collapseLength;
  const editButton = editable ? (
    <Tooltip title={disabled ? disabledReason : t("common.edit")}>
      <Button
        type="text"
        size="small"
        className="!size-6 !shrink-0 !text-muted-foreground"
        icon={<Pencil size={14} />}
        disabled={disabled}
        aria-label={ariaLabel || t("common.edit")}
        onClick={enterEdit}
      />
    </Tooltip>
  ) : null;

  return (
    <div className={cn("flex flex-col gap-1", className)}>
      <div className="flex items-start gap-1">
        <span
          className={cn(
            "min-w-0 flex-1 whitespace-pre-wrap break-words",
            canEdit && "cursor-pointer",
            !value && "text-muted-foreground"
          )}
          onClick={canEdit ? enterEdit : undefined}
        >
          {collapsible && !expanded
            ? `${value.slice(0, collapseLength)}...`
            : value || placeholder}
        </span>
        {editButton}
      </div>
      {collapsible && (
        <Button
          type="link"
          size="small"
          icon={expanded ? <Minimize size={16} /> : <Maximize size={16} />}
          onClick={() => setExpanded((prev) => !prev)}
          className="self-start !h-auto !p-0"
        >
          {expanded
            ? t("mcpConfig.toolsList.button.collapse")
            : t("mcpConfig.toolsList.button.expand")}
        </Button>
      )}
    </div>
  );
}
