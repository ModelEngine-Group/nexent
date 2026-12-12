// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { useId, useLayoutEffect, useRef, useState } from "react";
import { App, Button, Input } from "antd";
import { Pencil } from "lucide-react";
import { useTranslation } from "react-i18next";

import { Can } from "@/components/permission/Can";
import { NAME_CHECK_STATUS } from "@/const/agentConfig";
import knowledgeBasePollingService from "@/services/knowledgeBasePollingService";
import knowledgeBaseService from "@/services/knowledgeBaseService";
import { checkKnowledgeBaseName } from "@/services/uploadService";
import type { KnowledgeBase } from "@/types/knowledgeBase";

const titleClassName = "text-xl font-semibold text-[var(--color-text-primary)]";

interface KnowledgeBaseDetailTitleProps {
  name: string;
  knowledgeBase?: KnowledgeBase;
  onChange?: (knowledgeBase: KnowledgeBase) => void;
}

export default function KnowledgeBaseDetailTitle({
  name,
  knowledgeBase,
  onChange,
}: KnowledgeBaseDetailTitleProps) {
  const { t } = useTranslation("common");
  const { message } = App.useApp();
  const errorId = useId();
  const [draft, setDraft] = useState<string | null>(null);
  const [error, setError] = useState<string>();
  const [saving, setSaving] = useState(false);
  const savingRef = useRef(false);
  const latest = useRef<{
    knowledgeBase: KnowledgeBase;
    onChange: NonNullable<typeof onChange>;
  } | null>(null);
  useLayoutEffect(() => {
    latest.current =
      knowledgeBase && onChange ? { knowledgeBase, onChange } : null;
    return () => {
      latest.current = null;
    };
  }, [knowledgeBase, onChange]);

  const save = async () => {
    if (!knowledgeBase || draft === null || savingRef.current) return;
    const nextName = draft.trim();
    if (nextName === knowledgeBase.name) {
      setDraft(null);
      return;
    }
    if (!nextName) {
      setError(t("tenantResources.knowledgeBase.nameRequired"));
      return;
    }

    savingRef.current = true;
    setSaving(true);
    setError(undefined);
    try {
      const result = await checkKnowledgeBaseName(nextName, t);
      if (result.status !== NAME_CHECK_STATUS.AVAILABLE) {
        setError(
          t(
            result.status === NAME_CHECK_STATUS.CHECK_FAILED
              ? "tenantResources.knowledgeBase.nameCheckFailed"
              : "tenantResources.knowledgeBase.nameExists"
          )
        );
        return;
      }
      await knowledgeBaseService.updateKnowledgeBase(knowledgeBase.id, {
        knowledge_name: nextName,
      });
      const active = latest.current;
      if (active?.knowledgeBase.id === knowledgeBase.id) {
        active.onChange({ ...active.knowledgeBase, name: nextName });
        setDraft(null);
        message.success(t("tenantResources.knowledgeBase.updated"));
      }
      knowledgeBasePollingService.triggerKnowledgeBaseListUpdate(true);
    } catch (cause) {
      setError(
        cause instanceof Error && cause.message
          ? cause.message
          : t("tenantResources.knowledgeBase.updateFailed")
      );
    } finally {
      savingRef.current = false;
      setSaving(false);
    }
  };

  if (draft !== null && knowledgeBase && onChange) {
    return (
      <div className="w-[26rem] max-w-full">
        <Input
          autoFocus
          maxLength={100}
          aria-label={t("common.name")}
          aria-describedby={error ? errorId : undefined}
          aria-invalid={Boolean(error)}
          className={`!text-xl !font-semibold ${titleClassName}`}
          value={draft}
          status={error ? "error" : undefined}
          readOnly={saving}
          onChange={(event) => {
            setDraft(event.target.value);
            setError(undefined);
          }}
          onBlur={() => void save()}
          onKeyDown={(event) => {
            if (event.nativeEvent.isComposing) return;
            if (event.key === "Enter") {
              event.preventDefault();
              void save();
            } else if (event.key === "Escape" && !savingRef.current) {
              event.preventDefault();
              setDraft(null);
              setError(undefined);
            }
          }}
        />
        {error && (
          <p
            id={errorId}
            role="alert"
            className="mt-1 text-xs text-[var(--color-error)]"
          >
            {error}
          </p>
        )}
      </div>
    );
  }

  return (
    <div className="group/kb-title flex w-fit max-w-full flex-wrap items-center gap-1">
      <h2 className={`break-words ${titleClassName}`}>{name}</h2>
      {knowledgeBase && onChange && (
        <Can permission="kb:update">
          <Button
            type="text"
            size="small"
            className="group-hover/kb-title:opacity-100 focus-visible:opacity-100 [@media(hover:hover)]:opacity-0"
            aria-label={t("tenantResources.knowledgeBase.edit")}
            title={t("tenantResources.knowledgeBase.edit")}
            icon={<Pencil size={16} aria-hidden />}
            onClick={() => {
              setError(undefined);
              setDraft(knowledgeBase.name);
            }}
          />
        </Can>
      )}
    </div>
  );
}
