// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import {
  useImperativeHandle,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import { useSkillLocalDraft, type DraftActions } from "./useSkillLocalDraft";
import { Alert, App, Button, Form, Select } from "antd";
import { useTranslation } from "react-i18next";
import { useAuthorizationContext } from "@/components/providers/AuthorizationProvider";
import { useGroupList } from "@/hooks/group/useGroupList";
import { useTagDefinitions, useTagLibraries } from "@/hooks/useTagManagement";
import {
  createSkill,
  fetchSkillById,
  updateSkillById,
} from "@/services/agentConfigService";
import { fetchMyEditableSkills } from "@/services/skillRepositoryService";
import { tagManagementApi } from "@/services/tagManagementService";
import SkillCreationFiles from "@/components/skill/SkillCreationFiles";
import resourcePanel from "@/components/resource/resource-panel.module.css";
import SkillBasicInfo, { skillInfoLayout } from "./SkillBasicInfo";
import SkillGroupSelection from "@/components/skill/SkillGroupSelection";
import SkillConfigurationHeader from "@/components/skill/SkillConfigurationHeader";
import { isValidSkillDraftPath } from "@/lib/skillCreationDraft";
import type { SkillChatPayload } from "@/lib/skillChatDraft";
import type { SkillFileContent } from "@/types/skill";
import log from "@/lib/logger";

interface EditorDraft {
  name: string;
  description: string;
  files: SkillFileContent[];
  group_ids: number[];
  ingroup_permission: "EDIT" | "READ_ONLY" | "PRIVATE";
  tag_value_ids: number[];
  sourceTags: string[];
  skillId: number | null;
  fingerprint: string;
  dirty: boolean;
  aclTouched: boolean;
  tagsTouched: boolean;
}

export default function SkillChatEditor({
  scopeKey,
  draftActions,
  payload,
  rawFiles,
  running,
  selectedPath,
  onDraftChange,
  onSaved,
  onBusyChange,
  onDraftHeaderChange,
}: {
  scopeKey: string | null;
  draftActions?: React.Ref<DraftActions>;
  payload: SkillChatPayload | null;
  rawFiles: Record<string, string>;
  running: boolean;
  selectedPath?: string;
  onDraftChange: (payload: SkillChatPayload) => void;
  onSaved: (payload: SkillChatPayload) => void;
  onBusyChange?: (busy: boolean) => void;
  onDraftHeaderChange?: (header: {
    name: string;
    savedAt: string | null;
    cacheError: boolean;
    pending: boolean;
  }) => void;
}) {
  const { t } = useTranslation("common");
  const { message, modal } = App.useApp();
  const { user, hasPermission, getAccessibleGroupIds } =
    useAuthorizationContext();
  const accessible = getAccessibleGroupIds();
  const {
    data: groups,
    isLoading: groupsLoading,
    isError: groupsError,
    refetch: refreshGroups,
  } = useGroupList(user?.tenantId ?? null);
  const {
    data: libraries,
    loading: librariesLoading,
    error: librariesError,
    refresh: refreshLibraries,
  } = useTagLibraries();
  const bucket = libraries?.find(
    (item) => item.bucket_key === "default_resource"
  );
  const {
    data: definitions,
    loading: tagsLoading,
    error: tagsError,
    refresh: refreshTags,
  } = useTagDefinitions(bucket?.bucket_id ?? null);
  const values = useMemo(
    () =>
      (definitions ?? [])
        .filter((definition) => definition.status === "active")
        .flatMap((definition) =>
          (definition.values ?? [])
            .filter((value) => value.status === "active")
            .map((value) => ({ ...value, definition }))
        ),
    [definitions]
  );
  const [form] = Form.useForm();
  const [draft, setDraft] = useState<EditorDraft | null>(null);
  const draftRef = useRef<EditorDraft | null>(null);
  const [tab, setTab] = useState("configure");
  const [saving, setSaving] = useState(false);
  const busy = useRef(false);
  const draftName = draft?.name ?? payload?.name ?? "";
  const [error, setError] = useState<string | null>(null);
  const [lookup, setLookup] = useState<"checking" | "ready" | "error">(
    "checking"
  );
  const [lookupVersion, setLookupVersion] = useState(0);
  const [hydrated, setHydrated] = useState(false);
  const fingerprint = payload ? JSON.stringify(payload) : "";
  const incoming = useRef({ payload, fingerprint, accessible });
  incoming.current = { payload, fingerprint, accessible };
  const valuesRef = useRef(values);
  valuesRef.current = values;
  const wasRunning = useRef(running);
  const setCurrent = (next: EditorDraft | null) => {
    draftRef.current = next;
    setDraft(next);
  };
  const asPayload = (current: EditorDraft): SkillChatPayload => ({
    name: current.name,
    description: current.description,
    source: "custom",
    tags: current.tagsTouched
      ? valuesRef.current
          .filter((value) => current.tag_value_ids.includes(value.value_id))
          .map((value) => value.display_value)
      : current.sourceTags,
    content:
      current.files.find((file) => file.path === "SKILL.md")?.content ?? "",
    files: current.files
      .filter((file) => file.path !== "SKILL.md")
      .map(({ path, content }) => ({ path, content })),
  });
  const seed = (source: SkillChatPayload, key: string): EditorDraft => ({
    name: source.name,
    description: source.description,
    files: [{ path: "SKILL.md", content: source.content }, ...source.files],
    group_ids: incoming.current.accessible,
    ingroup_permission: "READ_ONLY",
    tag_value_ids: [],
    sourceTags: source.tags,
    skillId: null,
    fingerprint: key,
    dirty: false,
    aclTouched: false,
    tagsTouched: false,
  });
  const restoredDraft = useRef<EditorDraft | null>(null);
  const local = useSkillLocalDraft<EditorDraft>(scopeKey, (saved) => {
    const next = { ...saved, dirty: true, fingerprint };
    restoredDraft.current = next;
    setCurrent(next);
    form.setFieldsValue(next);
    onDraftChange(asPayload(next));
    setLookupVersion((value) => value + 1);
  });
  useImperativeHandle(
    draftActions,
    () => ({ flush: local.flush, clear: local.clear }),
    [local.flush, local.clear]
  );
  useEffect(() => {
    onDraftHeaderChange?.({
      name: draftName,
      savedAt: local.savedAt,
      cacheError: local.failed,
      pending: local.pending,
    });
  }, [
    local.failed,
    local.pending,
    draftName,
    onDraftHeaderChange,
    local.savedAt,
  ]);
  useEffect(() => {
    const source = incoming.current;
    const next = source.payload
      ? seed(source.payload, source.fingerprint)
      : null;
    setCurrent(next);
    if (next) form.setFieldsValue(next);
    setHydrated(true);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [scopeKey, form]);
  useEffect(() => {
    if (!hydrated) return;
    const current = draftRef.current;
    const finished = wasRunning.current && !running;
    wasRunning.current = running;
    const source = incoming.current;
    if (
      !source.payload ||
      running ||
      current?.fingerprint === source.fingerprint
    )
      return;
    if (current?.dirty && !finished) return;
    const next = seed(source.payload, source.fingerprint);
    setTab("configure");
    if (current?.name === next.name) {
      next.skillId = current.skillId;
      next.group_ids = current.group_ids;
      next.ingroup_permission = current.ingroup_permission;
      next.aclTouched = current.aclTouched;
      if (current.tagsTouched) {
        next.tag_value_ids = current.tag_value_ids;
        next.tagsTouched = true;
      }
    }
    setCurrent(next);
    form.setFieldsValue(next);
    // Stream updates must not replace a dirty local draft unless that generation just finished.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [fingerprint, running, hydrated, form]);
  useEffect(() => {
    const current = draftRef.current;
    if (!current || current.tagsTouched || tagsLoading) return;
    const seen = new Set<number>();
    const ids = values
      .filter((value) => {
        if (
          !current.sourceTags.some(
            (tag) => tag.toLowerCase() === value.display_value.toLowerCase()
          )
        )
          return false;
        if (
          value.definition.selection_mode === "single_select" &&
          seen.has(value.definition.definition_id)
        )
          return false;
        seen.add(value.definition.definition_id);
        return true;
      })
      .map((value) => value.value_id);
    if (JSON.stringify(ids) === JSON.stringify(current.tag_value_ids)) return;
    const next = { ...current, tag_value_ids: ids };
    setCurrent(next);
    form.setFieldValue("tag_value_ids", ids);
  }, [values, tagsLoading, fingerprint, hydrated, form]);
  const { queue } = local;
  useEffect(() => {
    if (
      !local.ready ||
      !hydrated ||
      !draft ||
      running ||
      draft === restoredDraft.current
    )
      return;
    if (
      draft.dirty ||
      draft.name ||
      draft.description ||
      draft.files.some((file) => file.content)
    ) {
      queue(draft.name, draft);
    }
  }, [draft, hydrated, running, queue, local.ready]);
  useEffect(() => {
    if (!hydrated || !incoming.current.payload || running) return;
    let cancelled = false;
    setLookup("checking");
    void (async () => {
      try {
        const cachedId = draftRef.current?.skillId;
        let found: {
          skill_id: number;
          group_ids?: number[];
          ingroup_permission?: string | null;
        } | null = null;
        if (cachedId) {
          const response = await fetchSkillById(cachedId);
          if (!response.success || !response.data)
            throw new Error(response.message);
          found = response.data;
        } else if (incoming.current.payload?.name.trim()) {
          for (let page = 1; ; page += 1) {
            const result = await fetchMyEditableSkills({
              ownership: "created",
              search: incoming.current.payload!.name,
              page,
              page_size: 100,
              new_skill_padding: false,
            });
            const item = result.items.find(
              (item) =>
                "skill_id" in item &&
                item.name === incoming.current.payload?.name
            );
            if (item && "skill_id" in item) {
              found = item;
              break;
            }
            if (page >= result.pagination.total_pages) break;
          }
        }
        if (cancelled) return;
        const current = draftRef.current;
        if (current && found) {
          const next = { ...current, skillId: found.skill_id };
          if (!current.aclTouched) {
            next.group_ids = found.group_ids ?? current.group_ids;
            next.ingroup_permission = ["EDIT", "READ_ONLY", "PRIVATE"].includes(
              found.ingroup_permission ?? ""
            )
              ? (found.ingroup_permission as EditorDraft["ingroup_permission"])
              : current.ingroup_permission;
          }
          setCurrent(next);
          form.setFieldsValue({
            group_ids: next.group_ids,
            ingroup_permission: next.ingroup_permission,
          });
        }
        setLookup("ready");
      } catch {
        if (!cancelled) setLookup("error");
      }
    })();
    return () => {
      cancelled = true;
    };
    // Resolve persisted resources for this generated version without rerunning on each local edit.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [hydrated, fingerprint, running, lookupVersion, form]);
  const change = (fields: Partial<EditorDraft>) => {
    const current = draftRef.current;
    if (!current) return;
    const next = { ...current, ...fields, dirty: true };
    setCurrent(next);
    onDraftChange(asPayload(next));
  };
  const nextStep = async () => {
    if (busy.current || running || !draftRef.current) return;
    try {
      await form.validateFields(["name", "description", "tag_value_ids"]);
      if (
        draftRef.current.files.some((file) => !isValidSkillDraftPath(file.path))
      )
        throw new Error(t("skillCreation.invalidPath"));
      setError(null);
      setTab("groups");
    } catch (caught) {
      if (!(caught && typeof caught === "object" && "errorFields" in caught))
        setError(
          caught instanceof Error
            ? caught.message
            : t("ui.localization.skillSaveFailed")
        );
    }
  };
  const save = async () => {
    const current = draftRef.current;
    if (!current || busy.current || running || lookup !== "ready") return;
    busy.current = true;
    onBusyChange?.(true);
    setSaving(true);
    setError(null);
    try {
      await form.validateFields();
      if (current.files.some((file) => !isValidSkillDraftPath(file.path)))
        throw new Error(t("skillCreation.invalidPath"));
      const data = asPayload({ ...current, tagsTouched: true });
      const acl = {
        group_ids: current.group_ids,
        ingroup_permission: current.ingroup_permission,
      };
      let id = current.skillId;
      if (id) {
        const result = await updateSkillById(id, {
          ...data,
          tags: undefined,
          ...(current.aclTouched ? acl : {}),
        });
        if (!result.success) throw new Error(result.message);
      } else {
        const result = await createSkill({ ...data, tags: [], ...acl });
        if (!result.success) throw new Error(result.message);
        id = Number(result.data?.skill_id);
        if (!Number.isSafeInteger(id) || id <= 0) {
          setLookup("error");
          throw new Error(t("skillCreation.missingCreatedId"));
        }
        setCurrent({ ...current, skillId: id, tagsTouched: true });
      }
      if (!current.skillId || current.tagsTouched)
        await tagManagementApi.replaceAssignments("skill", String(id), {
          value_ids: current.tag_value_ids,
        });
      const submitted = {
        ...current,
        sourceTags: data.tags,
        skillId: id,
        dirty: false,
        aclTouched: false,
      };
      restoredDraft.current = submitted;
      setCurrent(submitted);
      if (!(await local.clear())) message.warning(t("skillDraft.clearFailed"));
      onSaved(data);
      message.success(t("ui.localization.skillSaved"));
    } catch (caught) {
      if (caught && typeof caught === "object" && "errorFields" in caught)
        setTab("configure");
      else {
        log.error("Failed to save skill creation draft", caught);
        setError(
          caught instanceof Error
            ? caught.message
            : t("ui.localization.skillSaveFailed")
        );
      }
    } finally {
      busy.current = false;
      onBusyChange?.(false);
      setSaving(false);
    }
  };
  const unavailable =
    !local.ready || running || saving || !hasPermission("skill:create");
  const visibleFiles =
    draft?.files ??
    Object.entries(rawFiles).map(([path, content]) => ({ path, content }));
  const unmatchedTags = (draft?.sourceTags ?? []).filter(
    (tag) =>
      !values.some(
        (value) => value.display_value.toLowerCase() === tag.toLowerCase()
      )
  );
  return (
    <section
      aria-label={t("skillChat.title")}
      className="flex min-h-[600px] w-full min-w-0 flex-col border-t border-border bg-muted/30 lg:min-h-0 lg:w-auto lg:flex-1 lg:border-t-0 lg:border-l"
    >
      {local.dialog}
      <SkillConfigurationHeader
        groupStep={tab === "groups"}
        actions={
          <>
            {tab === "groups" && (
              <Button
                disabled={unavailable}
                onClick={() => setTab("configure")}
              >
                {t("skillCreation.previous")}
              </Button>
            )}
            <Button
              type="primary"
              className="min-w-[88px]"
              loading={saving}
              disabled={
                unavailable ||
                !draft ||
                lookup !== "ready" ||
                (tab === "groups" && (groupsLoading || groupsError)) ||
                tagsLoading ||
                librariesLoading ||
                Boolean(tagsError || librariesError)
              }
              onClick={tab === "configure" ? nextStep : save}
            >
              {t(tab === "configure" ? "skillCreation.next" : "common.confirm")}
            </Button>
          </>
        }
      />
      <div className="flex min-h-0 flex-1 flex-col overflow-hidden px-4 pb-4 [&>.ant-alert]:shrink-0">
        {running && (
          <Alert
            type="info"
            title={t("skillChat.generating")}
            className="mb-3"
          />
        )}
        {!draft && (
          <Alert
            type="info"
            title={t("skillChat.waitDraft")}
            className="mb-3"
          />
        )}
        {error && <Alert type="error" title={error} className="mb-3" />}
        {(tagsError || librariesError) && (
          <Alert
            type="error"
            title={t("skillChat.tagsFailed")}
            action={
              <Button
                onClick={() => {
                  void refreshLibraries();
                  void refreshTags();
                }}
              >
                {t("repository.common.retry")}
              </Button>
            }
            className="mb-3"
          />
        )}
        {lookup === "error" && (
          <Alert
            type="warning"
            title={t("skillChat.lookupFailed")}
            action={
              <Button onClick={() => setLookupVersion((value) => value + 1)}>
                {t("repository.common.retry")}
              </Button>
            }
            className="mb-3"
          />
        )}
        {draft?.dirty &&
          payload &&
          draft.fingerprint !== fingerprint &&
          !running && (
            <Alert
              type="info"
              title={t("skillChat.newVersion")}
              action={
                <Button
                  onClick={() =>
                    modal.confirm({
                      title: t("skillChat.useGenerated"),
                      content: t("skillCreation.discardDraft"),
                      onOk: () => {
                        const next = seed(payload, fingerprint);
                        if (next.name === draftRef.current?.name)
                          next.skillId = draftRef.current.skillId;
                        setCurrent(next);
                        setLookupVersion((value) => value + 1);
                        form.setFieldsValue(next);
                        onDraftChange(asPayload(next));
                      },
                    })
                  }
                >
                  {t("skillChat.useGenerated")}
                </Button>
              }
              className="mb-3"
            />
          )}
        <Form
          form={form}
          {...(tab === "configure"
            ? skillInfoLayout
            : { layout: "vertical" as const })}
          className={`${resourcePanel.editForm} flex min-h-0 flex-1 flex-col`}
          disabled={unavailable || !draft}
          onValuesChange={(changed, all) =>
            change({
              ...all,
              aclTouched: Boolean(
                draft?.aclTouched ||
                "group_ids" in changed ||
                "ingroup_permission" in changed
              ),
              tagsTouched: Boolean(
                draft?.tagsTouched || "tag_value_ids" in changed
              ),
            })
          }
        >
          <div
            hidden={tab !== "configure"}
            className={`${resourcePanel.editSection} flex min-h-0 flex-1 flex-col [&[hidden]]:hidden`}
          >
            <SkillBasicInfo
              definitions={definitions ?? []}
              loading={tagsLoading || librariesLoading}
            >
              {!!unmatchedTags.length &&
                !draft?.tagsTouched &&
                !tagsLoading &&
                !librariesLoading && (
                  <Alert
                    type="warning"
                    title={t("skillCreation.unmatchedTags", {
                      tags: unmatchedTags.join(", "),
                    })}
                  />
                )}
            </SkillBasicInfo>
            <h3 className="mb-2 text-body-2 font-semibold">
              {t("skillRepository.detail.skillFiles")}
            </h3>
            <SkillCreationFiles
              fillAvailableHeight
              files={visibleFiles}
              savedRevision={local.revision}
              onSaveDraft={() => {
                if (!draftRef.current) return false;
                local.queue(draftRef.current.name, draftRef.current);
                return local.flush();
              }}
              selectedPath={selectedPath}
              onChange={(files) => change({ files })}
              disabled={unavailable || !draft}
            />
          </div>
          <div
            hidden={tab !== "groups"}
            className="min-h-0 overflow-y-auto rounded-lg bg-white p-4"
          >
            <Form.Item
              name="ingroup_permission"
              label={t("skillCreation.groupPermission")}
            >
              <Select
                options={(["EDIT", "READ_ONLY", "PRIVATE"] as const).map(
                  (value) => ({
                    value,
                    label: t(
                      `tenantResources.knowledgeBase.permission.${value}`
                    ),
                  })
                )}
              />
            </Form.Item>
            <Form.Item name="group_ids" label={t("skillCreation.selectGroups")}>
              <SkillGroupSelection
                groups={(groups?.groups ?? []).filter((group) =>
                  accessible.includes(group.group_id)
                )}
                loading={groupsLoading}
                isError={groupsError}
                disabled={unavailable || !draft}
                onRetry={() => {
                  void refreshGroups();
                }}
              />
            </Form.Item>
          </div>
        </Form>
      </div>
    </section>
  );
}
