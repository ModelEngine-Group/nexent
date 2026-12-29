// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import { useCallback, useMemo, useRef, useState } from "react";
import { App } from "antd";
import { useTranslation } from "react-i18next";
import { Drawer } from "antd";
import { useAuthorizationContext } from "@/components/providers/AuthorizationProvider";
import { Nl2SkillChatPanel } from "@/app/newchat/assistant-ui/nl2skill-chat-panel";
import {
  applySkillCreationEvent,
  buildEditedSkillFiles,
  buildSkillSavePayload,
  initialSkillCreationDraft,
  type SkillCreationEvent,
  type SkillChatPayload,
} from "@/lib/skillChatDraft";
import { skillDraftKey } from "@/lib/skillLocalDraft";
import { useSkillDiscard } from "./useSkillDiscard";
import type { DraftActions } from "./useSkillLocalDraft";
import SkillChatEditor from "./SkillChatEditor";
import SkillPanelTitle, {
  skillChatColumn,
  skillChatDrawerSize,
  skillDrawerHeader,
} from "./SkillPanelTitle";
import log from "@/lib/logger";

const EMPTY_SKILL_DRAFT: SkillChatPayload = {
  name: "",
  description: "",
  source: "custom",
  tags: [],
  content: "",
  files: [],
};

export default function SkillChatCreateModal({
  open,
  onClose,
  onSuccess,
}: {
  open: boolean;
  onClose: () => void;
  onSuccess: () => void | Promise<void>;
}) {
  const { t, i18n } = useTranslation("common");
  const { message, modal } = App.useApp();
  const { user } = useAuthorizationContext();
  const [sessionKey, setSessionKey] = useState(0);
  const [draft, setDraft] = useState(initialSkillCreationDraft);
  const draftRef = useRef(initialSkillCreationDraft);
  const [edited, setEdited] = useState<SkillChatPayload | null>(null);
  const [running, setRunning] = useState(false);
  const [saving, setSaving] = useState(false);
  const [dirty, setDirty] = useState(false);
  const [selectedPath, setSelectedPath] = useState("SKILL.md");
  const [draftHeader, setDraftHeader] = useState<{
    name: string;
    savedAt: string | null;
    cacheError: boolean;
    pending: boolean;
  } | null>(null);
  const checkpoint = useRef(initialSkillCreationDraft);
  const scopeKey = skillDraftKey(user, "create");
  const draftActions = useRef<DraftActions>(null);
  const { confirmDiscard: confirmClose } = useSkillDiscard();
  const generated = useMemo(() => buildSkillSavePayload(draft), [draft]);
  const headerName = (
    draftHeader?.name ??
    edited?.name ??
    generated?.name ??
    ""
  ).trim();
  const getDraftSnapshot = useCallback(
    () => ({
      ...(buildSkillSavePayload(draftRef.current) ?? {}),
      files: Object.entries(draftRef.current.files).map(([path, content]) => ({
        path,
        content,
      })),
    }),
    []
  );
  const handleEvent = useCallback(
    (event: SkillCreationEvent) => {
      if (
        (event.type === "target_files" && draftRef.current.complete) ||
        (event.type === "agent_new_run" && !draftRef.current.targets)
      ) {
        checkpoint.current = draftRef.current;
      }
      if (event.type === "agent_new_run") {
        setRunning(true);
        setEdited(null);
      }
      if (["step_count", "skill_body", "file_content"].includes(event.type))
        setRunning(true);
      let next = applySkillCreationEvent(draftRef.current, event);
      if (
        event.type === "error" ||
        (event.type === "stream_closed" && !next.complete)
      ) {
        next = checkpoint.current;
      }
      draftRef.current = next;
      setDraft(next);
      if (["skill_body", "file_content"].includes(event.type)) {
        setDirty(true);
      }
      if (["done", "error", "stream_closed"].includes(event.type))
        setRunning(false);
      if (event.type === "error")
        message.error(t("skillManagement.message.chatError"));
    },
    [message, t]
  );
  const clearCache = async () => {
    if (draftActions.current && !(await draftActions.current.clear())) {
      message.error(t("skillDraft.clearFailed"));
      return false;
    }
    return true;
  };
  const confirmDiscard = (action: () => void) => {
    if (running || saving) {
      message.warning(t("skillChat.waitForCompletion"));
      return;
    }
    if (dirty) {
      modal.confirm({
        title: t("skillChat.discardTitle"),
        content: t("skillChat.discardDescription"),
        okText: t("common.confirm"),
        cancelText: t("common.cancel"),
        onOk: action,
      });
    } else action();
  };
  const close = () => {
    if (running || saving) {
      message.warning(t("skillChat.waitForCompletion"));
      return;
    }
    const discard = async () => {
      if (await clearCache()) onClose();
    };
    if (!dirty) {
      onClose();
      return;
    }
    confirmClose(discard, 1000, async () => {
      if (!(await draftActions.current?.flush())) return false;
      onClose();
      return true;
    });
  };
  const newSession = () =>
    confirmDiscard(async () => {
      if (!(await clearCache())) return;
      setSessionKey((previous) => previous + 1);
      draftRef.current = initialSkillCreationDraft;
      checkpoint.current = initialSkillCreationDraft;
      setDraft(initialSkillCreationDraft);
      setEdited(null);
      setDirty(false);
      setSelectedPath("SKILL.md");
      setDraftHeader(null);
    });
  return (
    <Drawer
      placement="right"
      open={open}
      closable={{ placement: "end", "aria-label": t("common.close") }}
      title={
        <SkillPanelTitle
          name={headerName}
          title={headerName || t("skillChat.untitled")}
          subtitle={
            draftHeader?.cacheError
              ? t("skillChat.localSaveFailed")
              : draftHeader?.pending
                ? t("skillDraft.pending")
                : draftHeader?.savedAt
                  ? t("skillChat.localSavedAt", {
                      time: new Date(draftHeader.savedAt).toLocaleTimeString(),
                    })
                  : t("skillChat.localDraft")
          }
        />
      }
      onClose={() => close()}
      size={skillChatDrawerSize}
      styles={{
        header: skillDrawerHeader,
        section: {
          height: "100dvh",
          display: "flex",
          flexDirection: "column",
        },
        body: { minHeight: 0, flex: 1, overflow: "hidden", padding: 0 },
      }}
      footer={null}
      keyboard={!running && !saving}
    >
      <div className="flex h-full min-h-0 flex-col overflow-y-auto lg:flex-row lg:overflow-hidden">
        <section
          inert={saving}
          className={skillChatColumn}
          aria-label={t("skillChat.conversation")}
        >
          <div className="min-h-0 flex-1">
            <Nl2SkillChatPanel
              key={sessionKey}
              getDraftSnapshot={getDraftSnapshot}
              onStreamEvent={handleEvent}
              language={i18n.language?.startsWith("en") ? "en" : "zh"}
              availableFiles={Object.entries(draft.files).map(
                ([path, content]) => ({ path, content })
              )}
              onSkillFileSelect={setSelectedPath}
              onNewSession={newSession}
            />
          </div>
        </section>
        <SkillChatEditor
          key={sessionKey}
          scopeKey={scopeKey}
          draftActions={draftActions}
          payload={generated ?? EMPTY_SKILL_DRAFT}
          rawFiles={draft.files}
          running={running}
          selectedPath={selectedPath}
          onBusyChange={setSaving}
          onDraftHeaderChange={setDraftHeader}
          onDraftChange={(payload) => {
            draftRef.current = {
              ...draftRef.current,
              files: buildEditedSkillFiles(payload),
              metadata: null,
              complete: true,
              started: true,
            };
            setEdited(payload);
            setDirty(true);
          }}
          onSaved={(payload) => {
            setEdited(payload);
            setDirty(false);
            onClose();
            void Promise.resolve()
              .then(onSuccess)
              .catch((error) =>
                log.error("Failed to refresh saved skills", error)
              );
          }}
        />
      </div>
    </Drawer>
  );
}
