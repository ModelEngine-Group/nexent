// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import { useCallback, useEffect, useLayoutEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import {
  App,
  Button,
  Card,
  Empty,
  Flex,
  Input,
  Modal,
  Select,
  Space,
  Tag,
  Typography,
} from "antd";
import { MarkdownRenderer } from "@/components/common/markdownRenderer";
import { Can } from "@/components/permission/Can";
import { ApiError } from "@/services/api";
import {
  activateLongTermVersion,
  fetchLongTermActive,
  fetchLongTermVersion,
  fetchLongTermVersions,
  fetchLongTermDraft,
  publishLongTermDraft,
  saveLongTermDraft,
  type LongTermMemoryDraft,
  type LongTermMemoryVersion,
  type LongTermScope,
} from "@/services/memoryService";

const { Text, Title } = Typography;

export type DraftSaveState = "idle" | "pending" | "failed";

export function LongTermMemoryPanel({
  scope,
  onDraftSaveStateChange,
}: {
  scope: LongTermScope;
  onDraftSaveStateChange?: (scope: LongTermScope, state: DraftSaveState) => void;
}) {
  const { message, modal } = App.useApp();
  const { t, i18n } = useTranslation("common");
  const [active, setActive] = useState<LongTermMemoryVersion | null>(null);
  const [selected, setSelected] = useState<LongTermMemoryVersion | null>(null);
  const [versions, setVersions] = useState<LongTermMemoryVersion[]>([]);
  const [draft, setDraft] = useState("");
  const [editing, setEditing] = useState(false);
  const [preview, setPreview] = useState(false);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState(false);
  const [versionToActivate, setVersionToActivate] =
    useState<LongTermMemoryVersion | null>(null);
  const [activating, setActivating] = useState(false);
  const [savedDraft, setSavedDraft] = useState<LongTermMemoryDraft | null>(null);
  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState<"failed" | "conflict" | null>(null);
  const [latestDraft, setLatestDraft] = useState<{
    version: LongTermMemoryVersion | null;
    draft: LongTermMemoryDraft | null;
  } | null>(null);
  const [publishing, setPublishing] = useState(false);
  const dirty = editing && draft !== (savedDraft?.content ?? active?.content ?? "");
  const hasPendingEdits = dirty || saving;

  useLayoutEffect(() => {
    onDraftSaveStateChange?.(
      scope, hasPendingEdits ? (saveError ? "failed" : "pending") : "idle",
    );
  }, [scope, hasPendingEdits, saveError, onDraftSaveStateChange]);

  const load = useCallback(async () => {
    setLoading(true);
    setLoadError(false);
    try {
      const [current, history, persisted] = await Promise.all([
        fetchLongTermActive(scope),
        fetchLongTermVersions(scope),
        fetchLongTermDraft(scope),
      ]);
      setActive(current.version);
      setSelected(current.version);
      setSavedDraft(persisted);
      setDraft(persisted?.content ?? current.version?.content ?? "");
      setEditing(Boolean(persisted));
      setSaveError(null);
      setVersions(history.items);
    } catch {
      setLoadError(true);
      message.error(t("memory.longTerm.loadFailed"));
    } finally {
      setLoading(false);
    }
  }, [message, scope, t]);
  useEffect(() => {
    void load();
  }, [load]);
  useEffect(() => {
    if (scope !== "user" || editing) return;
    window.addEventListener("user-long-term-memory-updated", load);
    return () =>
      window.removeEventListener("user-long-term-memory-updated", load);
  }, [editing, load, scope]);

  useEffect(() => {
    if (!dirty || saving || saveError || loading || publishing) return;
    const timer = window.setTimeout(async () => {
      setSaving(true);
      try {
        setSavedDraft(await saveLongTermDraft(
          scope, draft, savedDraft?.revision ?? null, active?.version_id ?? null,
        ));
      } catch (error) {
        setSaveError(error instanceof ApiError && error.code === 409 ? "conflict" : "failed");
      } finally {
        setSaving(false);
      }
    }, 400);
    return () => window.clearTimeout(timer);
  }, [active, dirty, draft, loading, publishing, saveError, savedDraft, saving, scope]);

  useEffect(() => {
    const guard = (event: BeforeUnloadEvent) => {
      if (hasPendingEdits) {
        event.preventDefault();
        event.returnValue = "";
      }
    };
    window.addEventListener("beforeunload", guard);
    return () => window.removeEventListener("beforeunload", guard);
  }, [hasPendingEdits]);

  const reviewConflict = async () => {
    setSaving(true);
    try {
      const [{ version }, persisted] = await Promise.all([
        fetchLongTermActive(scope), fetchLongTermDraft(scope),
      ]);
      if (persisted?.revision === savedDraft?.revision && version?.version_id === active?.version_id) {
        // A temporary scope lock can also return 409 without changing either revision.
        setSaveError(null);
      } else {
        setLatestDraft({ version, draft: persisted });
      }
    } catch {
      message.error(t("memory.longTerm.loadFailed"));
    } finally {
      setSaving(false);
    }
  };

  const resolveConflict = (useLatest: boolean) => {
    if (!latestDraft) return;
    setActive(latestDraft.version);
    setSelected(latestDraft.version);
    setSavedDraft(latestDraft.draft);
    if (useLatest) {
      setDraft(latestDraft.draft?.content ?? latestDraft.version?.content ?? "");
    }
    setLatestDraft(null);
    setSaveError(null);
  };

  const choose = async (id: number) => {
    const value = await fetchLongTermVersion(scope, id);
    setSelected(value);
    setEditing(false);
    setPreview(false);
  };
  const publish = async () => {
    if (!savedDraft || dirty || saving || publishing) return;
    setPublishing(true);
    try {
      const { version } = await fetchLongTermActive(scope);
      const expected = version?.version_id ?? null;
      if (savedDraft.parent_version_id !== expected) {
        const confirmed = await modal.confirm({
          title: t("memory.longTerm.publishOverNewer"),
          content: t("memory.longTerm.publishOverNewerDescription"),
          okText: t("memory.longTerm.publish"),
        });
        if (!confirmed) return;
      }
      await publishLongTermDraft(scope, savedDraft.revision, expected);
      message.success(t("memory.longTerm.saved"));
      setPreview(false);
      await load();
    } catch {
      message.error(t("memory.longTerm.concurrentError"));
    } finally {
      setPublishing(false);
    }
  };
  const activate = () => {
    if (!selected) return;
    setVersionToActivate(selected);
  };
  const confirmActivation = async () => {
    if (!versionToActivate || activating) return;
    setActivating(true);
    try {
      await activateLongTermVersion(
        scope,
        versionToActivate.version_id,
        active?.version_id ?? null
      );
      setVersionToActivate(null);
      message.success(t("memory.longTerm.activated"));
      await load();
    } catch {
      message.error(t("memory.longTerm.activateFailed"));
    } finally {
      setActivating(false);
    }
  };
  const controls = (
    <Space wrap>
      {selected && !selected.is_active && (
        <Button onClick={activate}>{t("memory.longTerm.activate")}</Button>
      )}
      {!editing ? (
        <Button
          type="primary"
          onClick={() => {
            setDraft(savedDraft?.content ?? active?.content ?? "");
            setSelected(active);
            setEditing(true);
          }}
        >
          {t("memory.longTerm.edit")}
        </Button>
      ) : (
        <>
          <Button onClick={() => setPreview((value) => !value)}>
            {preview ? t("memory.longTerm.edit") : t("memory.longTerm.preview")}
          </Button>
          <Text type={saveError ? "danger" : "secondary"} role="status">
            {saveError === "conflict" ? t("memory.longTerm.draftConflict") :
              saveError ? t("memory.longTerm.draftSaveFailed") :
              dirty || saving ? t("memory.longTerm.draftSaving") :
              savedDraft ? t("memory.longTerm.draftSaved") : null}
          </Text>
          {saveError === "conflict" ? (
            <Button loading={saving} onClick={() => void reviewConflict()}>
              {t("memory.longTerm.reviewDraftConflict")}
            </Button>
          ) : saveError && (
            <Button onClick={() => setSaveError(null)}>{t("memory.longTerm.retry")}</Button>
          )}
          <Button type="primary" loading={publishing}
            disabled={!savedDraft || dirty || saving || loading} onClick={() => void publish()}>
            {t("memory.longTerm.publish")}
          </Button>
          <Button
            disabled={dirty || saving || publishing}
            onClick={() => {
              setEditing(false);
              setPreview(false);
              setSelected(active);
            }}
          >
            {t("memory.longTerm.closeEditor")}
          </Button>
        </>
      )}
    </Space>
  );

  return (
    <div className="panel-body long-term-memory-panel">
      <Modal
        open={latestDraft !== null}
        title={t("memory.longTerm.reviewDraftConflict")}
        onCancel={() => setLatestDraft(null)}
        footer={[
          <Button key="cancel" onClick={() => setLatestDraft(null)}>{t("common.cancel")}</Button>,
          <Button key="latest" onClick={() => resolveConflict(true)}>{t("memory.longTerm.useLatestDraft")}</Button>,
          <Button key="local" type="primary" onClick={() => resolveConflict(false)}>
            {t("memory.longTerm.saveMyEdits")}
          </Button>,
        ]}
      >
        <Text>{t("memory.longTerm.draftConflictDescription")}</Text>
        <Input.TextArea
          aria-label={t("memory.longTerm.latestDraft")}
          readOnly
          rows={6}
          value={latestDraft?.draft?.content ?? latestDraft?.version?.content ?? ""}
        />
      </Modal>
      <Modal
        open={versionToActivate !== null}
        title={t("memory.longTerm.activateConfirm")}
        okText={t("common.confirm")}
        cancelText={t("common.cancel")}
        confirmLoading={activating}
        onOk={() => void confirmActivation()}
        onCancel={() => {
          if (!activating) setVersionToActivate(null);
        }}
        closable={!activating}
        mask={{ closable: !activating }}
      >
        <Text>
          {t("memory.longTerm.activateConfirmDescription", {
            version: versionToActivate?.version_no,
          })}
        </Text>
      </Modal>
      <Flex justify="space-between" align="center" gap={8} wrap>
        <div>
          <Title level={4}>{t(`memory.longTerm.${scope}.title`)}</Title>
          <Text type="secondary">
            {t(`memory.longTerm.${scope}.description`)}
          </Text>
        </div>
        {scope === "tenant" ? (
          <Can permission="mem.tenant:create">{controls}</Can>
        ) : (
          controls
        )}
      </Flex>
      <Flex
        className="long-term-version-row"
        align="center"
        justify="space-between"
        gap={16}
        wrap="wrap"
      >
        <Select
          style={{ width: 320 }}
          className="long-term-version-selector"
          placeholder={t("memory.longTerm.versionHistory")}
          value={selected?.version_id}
          onChange={choose}
          disabled={dirty || saving || publishing}
          options={versions.map((v) => ({
            value: v.version_id,
            label: `V${v.version_no} · ${t(`memory.longTerm.source.${v.source}`)} · ${new Date(
              v.authored_at
            ).toLocaleString(i18n.resolvedLanguage)}`,
          }))}
        />
        {selected && (
          <Space wrap>
            <Tag color={selected.is_active ? "green" : "default"}>
              {selected.is_active
                ? t("memory.longTerm.active")
                : t("memory.longTerm.history")}
            </Tag>
            <Tag>{t(`memory.longTerm.source.${selected.source}`)}</Tag>
            {Boolean(selected.fallback_details?.used) && (
              <Tag color="orange">{t("memory.longTerm.fallback")}</Tag>
            )}
            <Text type="secondary">
              {new Date(selected.authored_at).toLocaleString(
                i18n.resolvedLanguage
              )}
            </Text>
          </Space>
        )}
      </Flex>
      <Card className="long-term-memory-card" loading={loading}>
        {editing ? (
          preview ? (
            <div className="long-term-memory-scroll">
              <MarkdownRenderer content={draft} />
            </div>
          ) : (
            <div className="long-term-memory-editor-shell">
              <Input.TextArea
                aria-label={t("memory.longTerm.editorLabel")}
                value={draft}
                onChange={(e) => setDraft(e.target.value)}
                className="long-term-memory-editor"
                disabled={publishing}
                maxLength={10000}
                showCount
              />
            </div>
          )
        ) : loadError ? (
          <Empty
            description={t("memory.longTerm.loadFailed")}
            image={Empty.PRESENTED_IMAGE_SIMPLE}
          >
            <Button onClick={() => void load()}>
              {t("memory.longTerm.retry")}
            </Button>
          </Empty>
        ) : selected?.content ? (
          <div className="long-term-memory-scroll">
            <MarkdownRenderer content={selected.content} />
          </div>
        ) : (
          <Empty description={t("memory.longTerm.empty")} />
        )}
      </Card>
    </div>
  );
}
