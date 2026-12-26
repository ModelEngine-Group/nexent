// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"use client";
import SkillHistory from "./SkillHistory";
import type { SkillRelease } from "@/services/resourceVersionService";
import { describeConversationRunError } from "@/lib/conversationRunError";

import {
  useState,
  useEffect,
  useRef,
  useCallback,
  type ChangeEvent,
  type ReactNode,
} from "react";
import { skillDraftKey } from "@/lib/skillLocalDraft";
import { useSkillLocalDraft } from "./useSkillLocalDraft";
import { useSkillAutoSave } from "./useSkillAutoSave";
import { useSkillDiscard } from "./useSkillDiscard";
import { useTranslation } from "react-i18next";
import { useQueryClient } from "@tanstack/react-query";
import {
  Alert,
  App,
  Modal,
  Drawer,
  Tabs,
  Form,
  Input,
  Button,
  message,
  Flex,
  Spin,
  Tooltip,
} from "antd";
import { Upload as UploadIcon, Trash2, MessageCircle, Box } from "lucide-react";
import { extractSkillInfo } from "@/lib/skillFileUtils";
import { conversationService } from "@/services/conversationService";
import { type SkillFormData, type SkillFileContent } from "@/types/skill";
import type { GrantDraft } from "@/types/resourceGrant";
import { ResourceGrantField } from "@/components/common/resource-grant/ResourceGrantField";
import ResourceGrantTable from "@/components/common/resource-grant/ResourceGrantTable";
import {
  grantQueryKeys,
  toGrantPayload,
} from "@/services/resourceGrantService";
import {
  fetchSkillsList,
  submitSkillForm,
  submitSkillFromFile,
  findSkillByName,
  type SkillListItem,
  type SkillData,
} from "@/services/skillService";
import type { MyEditableSkillItem } from "@/types/skillRepository";
import {
  fetchSkillById,
  fetchSkillFileContent,
  fetchSkillFiles,
  type SkillFileNode,
} from "@/services/agentConfigService";
import { normalizeSkillFiles } from "@/lib/skillFileUtils";
import log from "@/lib/logger";
import { getTenantResourceLimitMessage } from "@/const/errorMessageI18n";
import { useAuthorizationContext } from "@/components/providers/AuthorizationProvider";
import SkillBasicInfo from "./SkillBasicInfo";
import { tagManagementApi } from "@/services/tagManagementService";
import SkillDraftPanel from "./SkillDraftPanel";
import SkillPanelTitle, {
  skillChatColumn,
  skillChatDrawerSize,
  skillDrawerHeader,
} from "./SkillPanelTitle";
import SkillConfigurationHeader from "./SkillConfigurationHeader";
import { usePermission } from "@/hooks/permission/usePermission";
import resourcePanel from "@/components/resource/resource-panel.module.css";
import { RESOURCE_REPOSITORY_EDIT_DRAWER_WIDTH } from "@/const/resourceRepository";
import ResourceTagPicker from "@/components/tag/ResourceTagPicker";
import { useTagDefinitions, useTagLibraries } from "@/hooks/useTagManagement";
import { Nl2SkillChatPanel } from "@/app/newchat/assistant-ui/nl2skill-chat-panel";
import type { Nl2SkillStreamEvent } from "@/app/newchat/adapter/remote-chat-model-adapter";
import { readSkillDraftMetadata } from "@/lib/skillDraftMetadata";
import { getExplicitlyDeletedSkillFiles } from "@/lib/skillFileEdit";

const { TextArea } = Input;

type EditFields = Pick<SkillFormData, "name" | "description"> & {
  tag_value_ids?: number[];
  grant?: GrantDraft;
};
interface EditDraft {
  fields: EditFields;
  files: SkillFileContent[];
  deleted: string[];
  path: string;
  version?: string | null;
}

interface SkillBuildModalProps {
  repositoryLayout?: boolean;
  isOpen: boolean;
  onCancel: () => void;
  onSuccess: () => void | Promise<void>;
  onCreated?: (skillId: number) => void;
  editingSkill?: MyEditableSkillItem | null;
  onBeforeEditSave?: (skill: MyEditableSkillItem) => Promise<boolean>;
  zIndex?: number;
  initialTab?: "interactive" | "upload";
  bindingAction?: ReactNode;
  exportAction?: ReactNode;
}

function stripLeadingSkillFrontmatter(content: string): string {
  let normalizedContent = content;
  const frontmatterPattern = /^(?:\uFEFF)?---\r?\n[\s\S]*?\r?\n---(?:\r?\n)*/;

  while (frontmatterPattern.test(normalizedContent)) {
    normalizedContent = normalizedContent.replace(frontmatterPattern, "");
  }

  return normalizedContent;
}

function flattenSkillFiles(
  nodes: SkillFileNode[],
  skillName: string
): Array<{ path: string; previewStatus: "readable" | "unsupported" }> {
  const paths: Array<{
    path: string;
    previewStatus: "readable" | "unsupported";
  }> = [];
  const walk = (items: SkillFileNode[], parentPath = "") => {
    items.forEach((item) => {
      const isRootSkillDirectory =
        !parentPath && item.type === "directory" && item.name === skillName;
      const path = isRootSkillDirectory
        ? ""
        : parentPath
          ? `${parentPath}/${item.name}`
          : item.name;
      if (item.type === "file") {
        paths.push({
          path,
          previewStatus:
            item.preview_status === "unsupported" ? "unsupported" : "readable",
        });
      } else if (item.children?.length) {
        walk(item.children, path);
      }
    });
  };
  walk(nodes);
  return paths;
}

function sortSkillTabs(tabs: SkillFileContent[]): SkillFileContent[] {
  return [...tabs].sort((a, b) => {
    if (a.path === "SKILL.md") return -1;
    if (b.path === "SKILL.md") return 1;
    return a.path.localeCompare(b.path);
  });
}

export default function SkillBuildModal({
  isOpen,
  onCancel,
  onSuccess,
  onCreated,
  editingSkill,
  onBeforeEditSave,
  zIndex = 1000,
  initialTab = "interactive",
  repositoryLayout = false,
  bindingAction,
  exportAction,
}: SkillBuildModalProps) {
  const { t, i18n } = useTranslation("common");
  const { user } = useAuthorizationContext();
  const { checkpoint, checkpointTags, hasChanges, confirmDiscard } =
    useSkillDiscard();
  const [form] = Form.useForm<SkillFormData & { tag_value_ids?: number[] }>();
  const queryClient = useQueryClient();
  const isEditMode = Boolean(editingSkill);
  const [base, setBase] = useState<SkillRelease>();
  const [latestId, setLatestId] = useState<number>();
  // A queued edit may have been captured before the preceding save completed.
  const catalog = useRef<{ id?: number; baseId?: number }>({});
  const isRepositoryEdit = repositoryLayout && isEditMode;
  const { isReady, can } = usePermission();
  const showGroupSteps = isRepositoryEdit && isReady && can("group:view");
  const [groupStep, setGroupStep] = useState(false);
  const showGroupStep = showGroupSteps && groupStep;
  const creationConversationId = useRef<string | undefined>(undefined);
  const savedCreatorSkillId = useRef<number | undefined>(undefined);
  const [grant, setGrant] = useState<GrantDraft>();
  const [uploadGrant, setUploadGrant] = useState<GrantDraft>();
  const [activeTab, setActiveTab] = useState<string>(initialTab);
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [isLoadingEditFiles, setIsLoadingEditFiles] = useState(false);
  const [loadedEditSkillId, setLoadedEditSkillId] = useState<number | null>(
    null
  );
  const [editFilesError, setEditFilesError] = useState<string | null>(null);
  const explicitlyDeletedFilePathsRef = useRef<Set<string>>(new Set());
  const [allSkills, setAllSkills] = useState<SkillListItem[]>([]);
  const [uploadFile, setUploadFile] = useState<File | null>(null);
  const [uploadExtractedSkillName, setUploadExtractedSkillName] =
    useState<string>("");
  const [uploadExtractingName, setUploadExtractingName] = useState(false);
  const currentEditId = useRef<number | null>(null);
  const savedTagIds = useRef<number[] | null>(null);
  const [assignmentFailed, setAssignmentFailed] = useState(false);

  const {
    data: tagLibraries,
    loading: librariesLoading,
    error: librariesError,
    refresh: refreshLibraries,
  } = useTagLibraries();
  const defaultTagLibrary =
    tagLibraries?.find(
      (library) => library.bucket_key === "default_resource"
    ) ?? null;
  const {
    data: tagDefinitions,
    loading: tagsLoading,
    error: tagsError,
    refresh: refreshTagDefinitions,
  } = useTagDefinitions(defaultTagLibrary?.bucket_id ?? null);

  const [interactiveSkillName, setInteractiveSkillName] = useState<string>("");

  // Content input streaming state - multi-file tabs
  const [skillTabs, setSkillTabs] = useState<SkillFileContent[]>([
    { path: "SKILL.md", content: "" },
  ]);
  const [activeSkillTab, setActiveSkillTab] = useState<string>("SKILL.md");
  const [isStreaming, setIsStreaming] = useState(false);

  const [fieldRevision, setFieldRevision] = useState(0);
  const canDraft =
    isOpen &&
    isRepositoryEdit &&
    loadedEditSkillId === editingSkill?.skill_id &&
    editingSkill?.permission !== "READ_ONLY" &&
    !editFilesError;
  const { modal } = App.useApp();
  const restoredVersion = useRef<string | null | undefined>(undefined);
  const restoredFiles = useRef<SkillFileContent[] | null>(null);
  const [editVersion, setEditVersion] = useState<string | null>();
  const local = useSkillLocalDraft<EditDraft>(
    canDraft ? skillDraftKey(user, "edit", editingSkill?.skill_id) : null,
    (draft) => {
      const { tag_value_ids, name, description } = draft.fields;
      form.setFieldsValue({
        name,
        description,

        ...(savedTagIds.current && tag_value_ids ? { tag_value_ids } : {}),
      });
      setGrant(draft.fields.grant);
      restoredFiles.current = draft.files;
      restoredVersion.current = draft.version;
      setSkillTabs(draft.files);
      setActiveSkillTab(draft.path);
      explicitlyDeletedFilePathsRef.current = new Set(draft.deleted);
      if (draft.version && editVersion && draft.version !== editVersion)
        message.warning(t("skillDraft.versionChanged"));
    },
    true
  );
  const auto = useSkillAutoSave(
    canDraft ? (editingSkill?.skill_id ?? null) : null
  );
  const [closing, setClosing] = useState(false);
  const closingRef = useRef(false);

  const skillBodyBufferRef = useRef("");
  const streamHasDraftRef = useRef(false);
  const previousTabsRef = useRef<SkillFileContent[] | null>(null);
  const previousDraftFieldsRef = useRef<Partial<SkillFormData> | null>(null);

  // Refs for per-tab scroll state: tracks whether each textarea should auto-scroll
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  const textareaRefs = useRef<Record<string, any>>({});
  const shouldAutoScrollRef = useRef<Record<string, boolean>>({});

  // Detect if the textarea is currently near the bottom (within threshold pixels)
  const isTextareaAtBottom = (tabPath: string): boolean => {
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    const ref = textareaRefs.current[tabPath] as any;
    const textarea = ref?.resizableTextArea?.textArea || ref?.textArea || ref;
    if (!textarea) return true;
    return (
      textarea.scrollHeight - textarea.scrollTop - textarea.clientHeight < 20
    );
  };

  // Update shouldAutoScrollRef when user scrolls manually
  const handleTextareaScroll = (tabPath: string) => {
    shouldAutoScrollRef.current[tabPath] = isTextareaAtBottom(tabPath);
  };

  // Scroll textarea to bottom, respecting user scroll preference and throttled via RAF
  const scrollTextareaToBottom = (tabPath: string) => {
    if (!shouldAutoScrollRef.current[tabPath]) return;
    requestAnimationFrame(() => {
      // eslint-disable-next-line @typescript-eslint/no-explicit-any
      const ref = textareaRefs.current[tabPath] as any;
      const textarea = ref?.resizableTextArea?.textArea || ref?.textArea || ref;
      if (textarea) {
        textarea.scrollTop = textarea.scrollHeight;
      }
    });
  };

  // Track current tabs during streaming to avoid stale closure issues
  const streamingTabsRef = useRef<SkillFileContent[]>([
    { path: "SKILL.md", content: "" },
  ]);

  useEffect(() => {
    if (!isOpen) return;
    let cancelled = false;
    fetchSkillsList()
      .then((list) => {
        if (!cancelled) {
          setAllSkills(list);
        }
      })
      .catch((err) => {
        log.error("Failed to load skills for SkillBuildModal", err);
      });
    return () => {
      cancelled = true;
    };
  }, [isOpen]);

  useEffect(() => {
    setGrant(undefined);
    setUploadGrant(undefined);
  }, [isOpen, editingSkill?.skill_id]);

  useEffect(() => {
    if (!isOpen) {
      creationConversationId.current = undefined;
      savedCreatorSkillId.current = undefined;
      setActiveTab(initialTab);
      setUploadFile(null);
      setInteractiveSkillName("");
      setUploadExtractingName(false);
      setUploadExtractedSkillName("");
      setSkillTabs([{ path: "SKILL.md", content: "" }]);
      streamingTabsRef.current = [{ path: "SKILL.md", content: "" }];
      shouldAutoScrollRef.current = {};
      setActiveSkillTab("SKILL.md");
      setIsStreaming(false);
      skillBodyBufferRef.current = "";
      streamHasDraftRef.current = false;
      previousTabsRef.current = null;
      previousDraftFieldsRef.current = null;
      explicitlyDeletedFilePathsRef.current = new Set();
      setLoadedEditSkillId(null);
      setEditFilesError(null);
      setIsLoadingEditFiles(false);
    }
  }, [isOpen, initialTab]);

  // Detect create/update mode when extracted skill name changes (upload tab)
  const [uploadIsCreateMode, setUploadIsCreateMode] = useState(true);
  useEffect(() => {
    const nameValue = uploadExtractedSkillName.trim();
    if (nameValue) {
      const matched = findSkillByName(nameValue, allSkills);
      setUploadIsCreateMode(!matched);
    } else {
      setUploadIsCreateMode(true);
    }
  }, [uploadExtractedSkillName, allSkills]);

  useEffect(() => {
    if (!isOpen || !editingSkill) return;
    const skillName = editingSkill.name?.trim() || "";
    let cancelled = false;

    currentEditId.current = editingSkill.skill_id;
    savedTagIds.current = null;
    setAssignmentFailed(false);
    const applySkillInfo = (
      skill: Partial<SkillListItem> & { content?: string | null }
    ) => {
      if (cancelled) return;
      const nextName = skill.name?.trim() || skillName;
      setInteractiveSkillName(nextName);
      form.setFieldsValue({
        name: nextName,
        description: skill.description || "",
        source: skill.source || "custom",
        tags: Array.isArray(skill.tags) ? skill.tags : [],
      });
    };

    setActiveTab("interactive");
    explicitlyDeletedFilePathsRef.current = new Set();
    setGroupStep(false);
    setEditFilesError(null);
    setLoadedEditSkillId(null);
    setBase(undefined);
    catalog.current = {};
    setLatestId(undefined);
    setIsLoadingEditFiles(true);

    const loadEditFiles = async () => {
      try {
        const [result, tagIds] = await Promise.all([
          fetchSkillById(editingSkill.skill_id, undefined, true),
          isRepositoryEdit
            ? tagManagementApi
                .getAssignments("skill", String(editingSkill.skill_id))
                .then(({ assignments }) =>
                  assignments.map(({ value_id }) => value_id)
                )
                .catch(() => null)
            : null,
        ]);
        if (cancelled) return;
        if (!result.success || !result.data) {
          throw new Error("Skill unavailable");
        }
        const latest = result.data.latest_release;
        const skillInfo = result.data;
        const loadTabs = async () => {
          const resolvedSkillName = skillInfo.name?.trim() || skillName;
          const fileTree = await fetchSkillFiles(resolvedSkillName);
          const filePaths = flattenSkillFiles(
            normalizeSkillFiles(fileTree),
            resolvedSkillName
          );
          if (filePaths.length === 0) {
            throw new Error("Skill file tree is empty");
          }
          return Promise.all(
            filePaths.map(async ({ path, previewStatus }) => {
              if (previewStatus === "unsupported") {
                return { path, content: "", status: "unsupported" as const };
              }
              try {
                const result = await fetchSkillFileContent(
                  resolvedSkillName,
                  path
                );
                if (result.status === "unsupported") {
                  return { path, content: "", status: "unsupported" as const };
                }
                return {
                  path,
                  content:
                    path === "SKILL.md"
                      ? stripLeadingSkillFrontmatter(result.content)
                      : result.content,
                  status: "readable" as const,
                  encoding: result.encoding,
                };
              } catch (error) {
                log.error(`Failed to load skill file ${path}:`, error);
                return { path, content: "", status: "read_error" as const };
              }
            })
          );
        };
        const tabs = latest
          ? [
              { path: "SKILL.md", content: latest.content, status: "readable" as const },
              ...latest.files,
            ]
          : await loadTabs();
        if (!cancelled) {
          catalog.current = { id: latest?.id };
          setLatestId(latest?.id);
          const sortedTabs = sortSkillTabs(tabs);
          applySkillInfo(skillInfo);
          if (isRepositoryEdit) {
            savedTagIds.current = tagIds;
            setAssignmentFailed(tagIds === null);
            form.setFieldValue("tag_value_ids", tagIds ?? []);
          }
          restoredVersion.current = undefined;
          setEditVersion(
            result.data?.updated_at ??
              result.data?.update_time ??
              editingSkill.updated_at ??
              editingSkill.update_time
          );
          checkpoint(form.getFieldsValue(true), sortedTabs);
          setSkillTabs(sortedTabs);
          setActiveSkillTab(sortedTabs[0]?.path || "SKILL.md");
          if (
            sortedTabs.some(
              (tab) => tab.path === "SKILL.md" && tab.status === "read_error"
            )
          ) {
            setEditFilesError(t("skillManagement.message.loadFilesFailed"));
          }
          setLoadedEditSkillId(editingSkill.skill_id);
        }
      } catch (error) {
        log.error("Failed to load skill files for editing:", error);
        if (!cancelled) {
          setEditFilesError(t("skillManagement.message.loadFilesFailed"));
        }
      } finally {
        if (!cancelled) {
          setIsLoadingEditFiles(false);
        }
      }
    };

    void loadEditFiles();

    return () => {
      cancelled = true;
      currentEditId.current = null;
    };
  }, [isOpen, editingSkill?.skill_id, isRepositoryEdit]);

  const retryTagLoad = async () => {
    if (librariesError) void refreshLibraries();
    if (tagsError) void refreshTagDefinitions();
    if (!editingSkill || !assignmentFailed) return;
    const id = editingSkill.skill_id;
    try {
      const result = await tagManagementApi.getAssignments("skill", String(id));
      if (currentEditId.current !== id || savedTagIds.current !== null) return;
      const ids = result.assignments.map(({ value_id }) => value_id);
      savedTagIds.current = ids;
      checkpointTags(ids);
      form.setFieldValue("tag_value_ids", ids);
      setAssignmentFailed(false);
    } catch {
      message.error(t("skillChat.tagsFailed"));
    }
  };

  const handleNameChange = (event: ChangeEvent<HTMLInputElement>) => {
    const value = event.target.value;
    setInteractiveSkillName(value);
    form.setFieldsValue({ name: value });
    if (!value.trim()) {
      // Reset skillTabs when input is cleared
      setSkillTabs([{ path: "SKILL.md", content: "" }]);
      setActiveSkillTab("SKILL.md");
    }
  };

  const closeModal = () => {
    setGroupStep(false);
    form.resetFields();
    onCancel();
  };

  const submittingRef = useRef(false);
  const finishEdit = () => {
    if (auto.queue.changed()) void onSuccess();
    closeModal();
  };

  const handleModalClose = async () => {
    if (closingRef.current || isSubmitting) return;
    if (!canDraft) {
      closeModal();
      return;
    }
    if (isStreaming) {
      message.warning(t("skillChat.waitForCompletion"));
      return;
    }
    if (!auto.queue.hasWork()) {
      finishEdit();
      return;
    }
    closingRef.current = true;
    setClosing(true);
    try {
      if (await auto.queue.flush()) {
        finishEdit();
        return;
      }
      confirmDiscard(
        async () => {
          if (await local.clear()) finishEdit();
          else message.error(t("skillDraft.clearFailed"));
        },
        zIndex,
        async () => {
          if (!(await local.flush())) return false;
          finishEdit();
          return true;
        }
      );
    } finally {
      closingRef.current = false;
      setClosing(false);
    }
  };

  const handleManualSubmit = async (keepOpen = false) => {
    if (submittingRef.current || isSubmitting || isStreaming) return;
    submittingRef.current = true;
    try {
      if (isEditMode && (isLoadingEditFiles || editFilesError)) {
        message.error(
          editFilesError || t("skillManagement.message.loadFilesFailed")
        );
        return;
      }
      const submittedFields = form.getFieldsValue(true);
      const deletedPaths = [...explicitlyDeletedFilePathsRef.current];
      const { tag_value_ids: selectedTags = [], ...values } =
        await form.validateFields();
      if (isEditMode && editingSkill && onBeforeEditSave) {
        const shouldContinue = await onBeforeEditSave(editingSkill);
        if (!shouldContinue) {
          return;
        }
      }
      if (!keepOpen) setIsSubmitting(true);

      const skillTab = skillTabs.find((t) => t.path === "SKILL.md");
      const content = skillTab?.content || "";

      const extraFiles = skillTabs
        .filter(
          (t) =>
            t.path !== "SKILL.md" &&
            t.status !== "unsupported" &&
            t.status !== "read_error"
        )
        .map((t) => ({
          path: t.path,
          content: t.content || "",
          encoding: t.encoding,
        }));

      const saveSkillTags = async (id: number) => {
        await bindSavedSkill(id);
        const previous = savedTagIds.current;
        if (
          !isRepositoryEdit ||
          !previous ||
          (previous.length === selectedTags.length &&
            previous.every((key) => selectedTags.includes(key)))
        )
          return;
        try {
          await tagManagementApi.replaceAssignments("skill", String(id), {
            value_ids: selectedTags,
          });
          savedTagIds.current = selectedTags;
        } catch {
          throw new Error(t("skillCreation.tagUpdateFailed"));
        }
      };

      const saved = await submitSkillForm(
        {
          ...values,
          // Legacy flat tags are compatibility-only. Existing values are
          // preserved on edit; structured assignments are saved after the skill.
          tags: isEditMode ? (editingSkill?.tags ?? []) : [],
          content,
          files: isEditMode
            ? extraFiles
            : extraFiles.length > 0
              ? extraFiles
              : undefined,
          deleted_files: isEditMode
            ? getExplicitlyDeletedSkillFiles(
                deletedPaths,
                skillTabs.map((tab) => tab.path)
              )
            : undefined,
          grant:
            grant &&
            (!editingSkill ||
              queryClient.getQueryData<GrantDraft>(
                grantQueryKeys.resource("skill", String(editingSkill.skill_id))
              )?.can_manage_grants === true)
              ? toGrantPayload(grant)
              : undefined,
        } as SkillData,
        allSkills,
        keepOpen ? () => {} : onSuccess,
        keepOpen ? () => {} : closeModal,
        t,
        (editingSkill?.skill_id ?? savedCreatorSkillId.current)
          ? {
              mode: "edit",
              baseVersionId: catalog.current.baseId,
              catalogId: catalog.current.id,
              onVersionSaved: (id) => {
                catalog.current = { id };
                setLatestId(id);
                setBase(undefined);
                void queryClient.invalidateQueries({
                  queryKey: ["skill-history", editingSkill?.skill_id],
                });
              },
              skillId: editingSkill?.skill_id ?? savedCreatorSkillId.current,
              onSaved: saveSkillTags,
              silent: keepOpen,
            }
          : { mode: "create", onSaved: bindSavedSkill }
      );
      if (saved && keepOpen) {
        restoredVersion.current = undefined;
        checkpoint({ ...submittedFields, grant }, skillTabs);
        for (const path of deletedPaths) {
          if (!skillTabs.some((tab) => tab.path === path))
            explicitlyDeletedFilePathsRef.current.delete(path);
        }
      }
      return saved;
    } catch (error) {
      if (
        keepOpen &&
        error &&
        typeof error === "object" &&
        "errorFields" in error
      ) {
        if (!("outOfDate" in error && error.outOfDate)) setGroupStep(false);
        return false;
      }
      log.error("Skill create/update error:", error);
      const errorMessage = error instanceof Error ? error.message : "";
      if (errorMessage.includes("Skill changed.")) {
        message.error(t("resourceVersions.stale"));
        return;
      }
      if (errorMessage === t("skillCreation.tagUpdateFailed")) {
        message.error(errorMessage);
        return;
      }
      if (/already exists|409/.test(errorMessage)) {
        form.setFields([
          {
            name: "name",
            errors: [t("skillManagement.message.nameExists")],
          },
        ]);
        return;
      }
      if (!keepOpen)
        message.error(
          getTenantResourceLimitMessage(error, t) ||
            t("skillManagement.message.submitFailed")
        );
    } finally {
      submittingRef.current = false;
      setIsSubmitting(false);
    }
  };

  const { queue: saveQueue } = auto;
  const { queue: backup, clear, flush: flushBackup } = local;
  useEffect(() => {
    if (!canDraft || !local.ready) return;
    if (isStreaming) {
      saveQueue.pause();
      return;
    }
    const { name, description, tag_value_ids } = form.getFieldsValue(true);
    const fields = {
      name,
      description,
      grant,
      tag_value_ids,
    };
    const restored = restoredFiles.current === skillTabs;
    restoredFiles.current = null;
    if (!hasChanges(fields, skillTabs) && !saveQueue.saving()) {
      if (saveQueue.hasWork() || restored) {
        restoredVersion.current = undefined;
        saveQueue.schedule(undefined);
        void clear();
      }
      return;
    }
    const baseVersion = restoredVersion.current ?? editVersion;
    const conflict = Boolean(
      baseVersion && editVersion && baseVersion !== editVersion
    );
    backup(name, {
      fields,
      files: skillTabs,
      path: activeSkillTab,
      deleted: [...explicitlyDeletedFilePathsRef.current],
      version: baseVersion,
    });
    saveQueue.schedule({
      conflict,
      submit: () => handleManualSubmit(true),
      clearBackup: async () => {
        const removed = await clear();
        if (!removed) message.warning(t("skillDraft.clearFailed"));
        return removed;
      },
      backup: flushBackup,
    });
    // Only changes to skill data should restart the debounce timer.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [
    canDraft,
    editVersion,
    grant,
    local.ready,
    fieldRevision,
    skillTabs,
    isStreaming,
    form,
    saveQueue,
    backup,
    clear,
    flushBackup,
  ]);

  const handleUploadSubmit = async () => {
    if (!uploadFile) {
      message.warning(t("skillManagement.message.pleaseSelectFile"));
      return;
    }

    if (!uploadExtractedSkillName.trim()) {
      message.warning(t("skillManagement.form.nameRequired"));
      return;
    }

    setIsSubmitting(true);
    try {
      await submitSkillFromFile(
        uploadExtractedSkillName,
        uploadFile,
        allSkills,
        onSuccess,
        closeModal,
        t,
        (id) => {
          if (uploadGrant) {
            void queryClient.invalidateQueries({
              queryKey: ["grants-by-group"],
            });
          }
          onCreated?.(id);
        },
        uploadGrant && toGrantPayload(uploadGrant)
      );
    } finally {
      setIsSubmitting(false);
    }
  };

  useEffect(() => {
    streamingTabsRef.current = skillTabs;
  }, [skillTabs]);

  const getDraftSnapshot = useCallback((): Record<string, unknown> => {
    const values = form.getFieldsValue();
    return {
      name: values.name || "",
      description: values.description || "",
      tags: values.tags || [],
      files: streamingTabsRef.current
        .filter(
          (tab) => tab.status !== "unsupported" && tab.status !== "read_error"
        )
        .map((tab) => ({ ...tab })),
    };
  }, [form]);

  const targetedFilesRef = useRef<string[] | null>(null);

  const beginDraftStream = () => {
    if (streamHasDraftRef.current) return;
    previousTabsRef.current = streamingTabsRef.current.map((tab) => ({
      ...tab,
    }));
    const currentFields = form.getFieldsValue();
    previousDraftFieldsRef.current = {
      name: currentFields.name,
      description: currentFields.description,
      tags: currentFields.tags,
    };
    const targets = targetedFilesRef.current;
    const initialTabs = targets?.length
      ? streamingTabsRef.current.map((tab) =>
          targets.includes(tab.path) ? { ...tab, content: "" } : { ...tab }
        )
      : [{ path: "SKILL.md", content: "" }];
    streamHasDraftRef.current = true;
    skillBodyBufferRef.current = "";
    shouldAutoScrollRef.current = { "SKILL.md": true };
    streamingTabsRef.current = initialTabs;
    setSkillTabs(initialTabs);
    setActiveSkillTab("SKILL.md");
  };

  const appendFileDelta = (path: string, content: string) => {
    setSkillTabs((previous) => {
      const next = previous.some((tab) => tab.path === path)
        ? previous.map((tab) =>
            tab.path === path ? { ...tab, content: tab.content + content } : tab
          )
        : [...previous, { path, content }];
      streamingTabsRef.current = next;
      return next;
    });
  };

  const rollbackDraftStream = () => {
    if (previousTabsRef.current) {
      const restored = previousTabsRef.current.map((tab) => ({ ...tab }));
      streamingTabsRef.current = restored;
      setSkillTabs(restored);
    }
    if (previousDraftFieldsRef.current) {
      form.setFieldsValue(previousDraftFieldsRef.current);
      if (!isEditMode) {
        setInteractiveSkillName(previousDraftFieldsRef.current.name || "");
      }
    }
    previousTabsRef.current = null;
    previousDraftFieldsRef.current = null;
    streamHasDraftRef.current = false;
    setIsStreaming(false);
  };

  const handleAttemptRollback = (event: Nl2SkillStreamEvent): boolean => {
    if (event.type === "model_attempt_control" && event.phase === "rollback") {
      rollbackDraftStream();
      return true;
    }
    return false;
  };

  const handleNl2SkillStreamEvent = useCallback(
    (event: Nl2SkillStreamEvent) => {
      if (event.type === "target_files") {
        targetedFilesRef.current = event.paths?.length ? event.paths : null;
      }
      if (event.type === "agent_new_run" || event.type === "step_count") {
        setIsStreaming(true);
      }
      if (handleAttemptRollback(event)) return;

      if (
        event.type === "skill_metadata" ||
        event.type === "skill_body" ||
        event.type === "file_content"
      ) {
        beginDraftStream();
        setIsStreaming(true);
      }
      if (event.type === "skill_metadata") {
        const metadata = readSkillDraftMetadata(event);
        if (metadata) {
          const { name, description, tags } = metadata;
          if (!isEditMode) setInteractiveSkillName(name);
          form.setFieldsValue({
            ...(!isEditMode ? { name } : {}),
            description,
            tags,
          });
        }
      } else if (event.type === "skill_body") {
        skillBodyBufferRef.current += event.content || "";
        appendFileDelta("SKILL.md", event.content || "");
      } else if (event.type === "file_content") {
        appendFileDelta(event.path || "file.txt", event.content || "");
      } else if (event.type === "done") {
        previousTabsRef.current = null;
        previousDraftFieldsRef.current = null;
        streamHasDraftRef.current = false;
        targetedFilesRef.current = null;
        setIsStreaming(false);
        if (skillBodyBufferRef.current && !isRepositoryEdit) {
          message.success(t("skillManagement.message.skillReadyForSave"));
        }
      } else if (event.type === "error") {
        targetedFilesRef.current = null;
        rollbackDraftStream();
        message.error(
          describeConversationRunError(event)?.text ??
            t("skillManagement.message.chatError")
        );
      } else if (event.type === "stream_closed") {
        if (streamHasDraftRef.current) rollbackDraftStream();
        setIsStreaming(false);
        targetedFilesRef.current = null;
      }
    },
    // The helpers above operate on refs and stable React/Ant Design setters.
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [isEditMode, isRepositoryEdit, t]
  );

  const modalBodyFrame = "min(92vh, 760px)";
  const modalViewportFrame = "calc(100vh - 32px)";
  const saveFiles = async () => {
    if (!auto.queue.hasConflict()) return auto.queue.flush();
    return auto.queue.overwrite(
      async () =>
        await modal.confirm({
          title: t("skillDraft.overwrite"),
          content: t("skillDraft.versionChanged"),
          okText: t("skillDraft.overwrite"),
          cancelText: t("common.cancel"),
          okButtonProps: { danger: true },
          focusable: { autoFocusButton: "cancel" },
          zIndex: zIndex + 100,
        })
    );
  };

  const renderEditStatus = () => {
    if (!canDraft) return t("skillManagement.edit.title");
    switch (auto.status) {
      case "conflict":
        return (
          <span className="text-amber-600">
            {t(
              local.failed ? "skillChat.localSaveFailed" : "skillDraft.conflict"
            )}
            <Button
              type="link"
              size="small"
              style={{ fontSize: "inherit" }}
              onClick={() => void saveFiles()}
            >
              {t("skillDraft.overwrite")}
            </Button>
          </span>
        );
      case "pending":
        return t("skillDraft.unsaved");
      case "saving":
        return t("common.saving");
      case "saved":
        return t("skillDraft.serverSaved", { time: auto.time });
      case "failed":
        return (
          <span className="text-red-600">
            {t(
              local.failed ? "skillDraft.bothFailed" : "skillDraft.serverFailed"
            )}
            <Button
              type="link"
              size="small"
              onClick={() => void auto.queue.flush()}
            >
              {t("repository.common.retry")}
            </Button>
          </span>
        );
      default:
        return t("skillManagement.edit.title");
    }
  };
  const editingSkillName =
    editingSkill?.name?.trim() || interactiveSkillName.trim();
  const isEditContentReady =
    !isEditMode || loadedEditSkillId === editingSkill?.skill_id;

  const renderUploadTab = () => {
    const existingSkill = allSkills.find(
      (s) =>
        s.name.trim().toLowerCase() ===
        uploadExtractedSkillName.trim().toLowerCase()
    );

    const handleFileSelection = async (files: FileList | null) => {
      if (!files || files.length === 0) return;
      const file = files[files.length - 1];

      if (uploadFile) {
        message.warning(t("skillManagement.message.onlyOneFileAllowed"));
      }

      setUploadFile(file);
      setUploadExtractingName(true);
      try {
        const skillInfo = await extractSkillInfo(file);
        const extractedName = skillInfo?.name || "";
        const extractedDesc = skillInfo?.description || "";
        if (!extractedName || !extractedDesc) {
          setUploadFile(null);
          setUploadExtractedSkillName("");
          message.warning(
            t("skillManagement.message.nameOrDescriptionMissing")
          );
          return;
        }
        setUploadExtractedSkillName(extractedName);
      } finally {
        setUploadExtractingName(false);
      }
    };

    return (
      <div className="flex h-full min-h-0 flex-col overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-sm">
        <div className="border-b border-slate-200 bg-slate-50/80 px-5 py-4">
          <p className="text-sm font-semibold text-gray-800">
            {t("skillManagement.tabs.install")}
          </p>
          <p className="text-xs text-gray-500">
            {t("skillManagement.form.uploadHint")}
          </p>
        </div>

        <div className="flex flex-1 flex-col gap-4 p-5">
          <Spin spinning={uploadExtractingName}>
            <div>
              <label className="mb-1 block text-sm font-medium text-gray-700">
                {t("skillManagement.form.name")}
              </label>
              <Input
                value={uploadExtractedSkillName}
                readOnly
                placeholder={t(
                  "skillManagement.form.uploadSkillNamePlaceholder"
                )}
                style={{ fontWeight: 500 }}
                status={
                  existingSkill
                    ? "error"
                    : !uploadExtractedSkillName && uploadFile
                      ? "warning"
                      : undefined
                }
              />
              {uploadExtractedSkillName && existingSkill ? (
                <span className="ml-1 text-xs text-red-500">
                  {t("skillManagement.form.uploadSkillExists")}
                </span>
              ) : null}
              {uploadExtractedSkillName && !existingSkill ? (
                <span className="text-xs text-green-600">
                  {t("skillManagement.form.newSkillHint")}
                </span>
              ) : null}
            </div>
          </Spin>

          <ResourceGrantField
            resourceType="skill"
            tenantId={user?.tenantId}
            value={uploadGrant}
            onChange={setUploadGrant}
          />

          <label
            htmlFor="skill-upload-input"
            className="flex flex-1 cursor-pointer flex-col items-center justify-center rounded-2xl border-2 border-dashed border-slate-200 bg-slate-50/70 px-6 py-10 text-center transition-colors hover:border-blue-400 hover:bg-blue-50/50"
            onDragOver={(e) => {
              e.preventDefault();
              e.stopPropagation();
            }}
            onDragEnter={(e) => {
              e.preventDefault();
              e.stopPropagation();
            }}
            onDragLeave={(e) => {
              e.preventDefault();
              e.stopPropagation();
            }}
            onDrop={(e) => {
              e.preventDefault();
              e.stopPropagation();
              handleFileSelection(e.dataTransfer.files);
            }}
          >
            <UploadIcon className="mb-3 text-blue-600" size={48} />
            <p className="mb-2 text-base font-medium text-gray-700">
              {t("skillManagement.form.uploadDragText")}
            </p>
            <p className="text-sm text-gray-500">
              {t("skillManagement.form.uploadHint")}
            </p>
            <input
              id="skill-upload-input"
              type="file"
              accept=".md,.zip"
              className="hidden"
              onChange={(e) => handleFileSelection(e.target.files)}
            />
          </label>

          {uploadFile ? (
            <div className="rounded-lg border border-gray-200 bg-white">
              <div className="flex items-center justify-between border-b border-gray-100 bg-gray-50 px-3 py-2">
                <h4 className="m-0 text-sm font-medium text-gray-700">
                  {t("knowledgeBase.upload.completed")}
                </h4>
                <span className="text-xs text-gray-500">1</span>
              </div>
              <div className="flex items-center justify-between px-3 py-2 hover:bg-gray-50">
                <div className="min-w-0 flex-1">
                  <div className="truncate text-xs font-medium text-gray-700">
                    {uploadFile.name}
                  </div>
                </div>
                <Button
                  type="text"
                  danger
                  size="small"
                  className="ml-2 flex-shrink-0"
                  onClick={(event) => {
                    event.stopPropagation();
                    setUploadFile(null);
                    setUploadExtractedSkillName("");
                    const input = document.getElementById(
                      "skill-upload-input"
                    ) as HTMLInputElement;
                    if (input) input.value = "";
                  }}
                >
                  <Trash2 size={14} />
                </Button>
              </div>
            </div>
          ) : null}
        </div>
      </div>
    );
  };
  const bindSavedSkill = async (id: number) => {
    void queryClient.invalidateQueries({
      queryKey: grantQueryKeys.resource("skill", String(id)),
    });
    if (grant)
      void queryClient.invalidateQueries({ queryKey: ["grants-by-group"] });
    if (!editingSkill && !savedCreatorSkillId.current) onCreated?.(id);
    savedCreatorSkillId.current = id;
    if (creationConversationId.current) {
      await conversationService.bindTarget(
        Number(creationConversationId.current),
        {
          type: "skill",
          id,
        }
      );
    }
  };

  const renderChatPanel = () => (
    <Nl2SkillChatPanel
      getDraftSnapshot={getDraftSnapshot}
      targetSkillId={editingSkill?.skill_id}
      onConversationId={(id) => {
        creationConversationId.current = id;
      }}
      onStreamEvent={handleNl2SkillStreamEvent}
      language={i18n.language?.startsWith("en") ? "en" : "zh"}
      availableFiles={skillTabs.filter(
        (tab) => tab.status !== "unsupported" && tab.status !== "read_error"
      )}
      onSkillFileSelect={setActiveSkillTab}
    />
  );

  const grantField = (
    <ResourceGrantField
      resourceType="skill"
      resourceId={editingSkill ? String(editingSkill.skill_id) : undefined}
      tenantId={user?.tenantId}
      value={grant}
      onChange={setGrant}
    />
  );

  const renderDraftPanel = () => (
    <SkillDraftPanel
      form={form}
      skillTabs={skillTabs}
      setSkillTabs={setSkillTabs}
      onFileDeleted={(path) => {
        explicitlyDeletedFilePathsRef.current.add(path);
      }}
      onFileRenamed={(fromPath) => {
        explicitlyDeletedFilePathsRef.current.add(fromPath);
      }}
      activeSkillTab={activeSkillTab}
      setActiveSkillTab={setActiveSkillTab}
      className={isRepositoryEdit ? "flex-1" : undefined}
      repositoryEditor={repositoryLayout}
      readOnly={editingSkill?.permission === "READ_ONLY"}
      savedRevision={auto.revision}
      onDraftFieldsChange={() => setFieldRevision((v) => v + 1)}
      savingFiles={
        closing ||
        isSubmitting ||
        isLoadingEditFiles ||
        Boolean(editFilesError) ||
        !local.ready
      }
      onSaveFiles={isRepositoryEdit ? saveFiles : undefined}
      showRepositoryGroups={showGroupStep}
      repositoryBasicInfo={
        isRepositoryEdit ? (
          <SkillBasicInfo
            definitions={tagDefinitions ?? []}
            loading={Boolean(
              tagsLoading ||
              librariesLoading ||
              assignmentFailed ||
              librariesError ||
              tagsError
            )}
          >
            {(assignmentFailed || tagsError || librariesError) && (
              <Alert
                type="warning"
                title={t("tagManagement.message.assignmentsLoadFailed")}
                action={
                  <Button onClick={retryTagLoad}>
                    {t("repository.common.retry")}
                  </Button>
                }
              />
            )}
          </SkillBasicInfo>
        ) : undefined
      }
      repositoryGroupSettings={
        showGroupStep && editingSkill ? (
          <div className="rounded-lg bg-background p-4">
            <ResourceGrantTable
              key={editingSkill.skill_id}
              resourceType="skill"
              tenantId={user?.tenantId ?? null}
              resourceId={String(editingSkill.skill_id)}
              value={grant ?? null}
              onChange={(draft) => setGrant(draft ?? undefined)}
              disabled={closing || isSubmitting}
            />
          </div>
        ) : undefined
      }
      isStreaming={isStreaming}
      onNameChange={handleNameChange}
      textareaRefs={textareaRefs}
      shouldAutoScrollRef={shouldAutoScrollRef}
      onTextareaScroll={handleTextareaScroll}
      grantField={showGroupSteps ? undefined : grantField}
      tagEditor={
        isEditMode && editingSkill?.skill_id ? (
          <ResourceTagPicker
            open
            resourceType="skill"
            resourceId={String(editingSkill?.skill_id ?? "")}
            definitions={tagDefinitions ?? []}
            canEdit={editingSkill?.permission !== "READ_ONLY"}
          />
        ) : undefined
      }
    />
  );

  const tabItems = [
    {
      key: "interactive",
      label: (
        <Flex gap={6} align="center">
          <MessageCircle size={16} />
          <span>{t("skillManagement.tabs.interactive")}</span>
        </Flex>
      ),
    },
    {
      key: "upload",
      label: (
        <Flex gap={6} align="center">
          <Box size={16} />
          <span>{t("skillManagement.tabs.install")}</span>
        </Flex>
      ),
    },
  ];
  const visibleTabItems = isEditMode ? [tabItems[0]] : tabItems;

  const getConfirmButtonText = () => {
    if (isEditMode) {
      return t("skillManagement.mode.saveChanges");
    }
    if (activeTab === "interactive") {
      return t("skillManagement.mode.create");
    }
    return t("skillManagement.mode.create");
  };

  const Panel = repositoryLayout ? Drawer : Modal;
  return (
    <>
      <Panel
        title={
          repositoryLayout ? (
            <SkillPanelTitle
              name={editingSkillName}
              tags={editingSkill?.tags}
              title={
                isEditMode
                  ? editingSkillName || t("skillManagement.edit.title")
                  : t("skillManagement.title")
              }
              subtitle={
                isEditMode && editingSkillName ? renderEditStatus() : undefined
              }
            />
          ) : (
            <div>
              <div className="text-xl font-semibold leading-7 text-slate-900 dark:text-slate-100">
                {isEditMode
                  ? t("skillManagement.edit.title")
                  : t("skillManagement.title")}
                {bindingAction}
              </div>
              <div className="mt-1 text-sm font-normal text-slate-500 dark:text-slate-400">
                {isEditMode
                  ? t("skillManagement.edit.subtitle", {
                      name: editingSkillName,
                    })
                  : t("skillManagement.create.subtitle")}
              </div>
            </div>
          )
        }
        open={isOpen}
        {...(repositoryLayout
          ? {
              onClose: handleModalClose,
              extra: isRepositoryEdit ? exportAction : undefined,
              size: isRepositoryEdit
                ? skillChatDrawerSize
                : `min(${RESOURCE_REPOSITORY_EDIT_DRAWER_WIDTH}px, 100vw)`,
              closable: {
                placement: "end" as const,
                "aria-label": t("common.close"),
              },
              classNames: { footer: resourcePanel.footerActions },
            }
          : {
              onCancel: handleModalClose,
              centered: true,
              width: "min(1180px, calc(100vw - 32px))",
            })}
        destroyOnHidden
        zIndex={zIndex}
        styles={
          repositoryLayout
            ? {
                header: skillDrawerHeader,
                body: {
                  display: "flex",
                  flexDirection: "column",
                  minHeight: 0,
                  ...(isRepositoryEdit
                    ? { padding: 0, overflow: "hidden" }
                    : {}),
                },
              }
            : {
                container: {
                  display: "flex",
                  flexDirection: "column",
                  maxHeight: modalViewportFrame,
                  overflow: "hidden",
                },
                body: {
                  display: "flex",
                  flex: "1 1 auto",
                  flexDirection: "column",
                  height: modalBodyFrame,
                  maxHeight: modalBodyFrame,
                  minHeight: 0,
                  overflow: "hidden",
                },
              }
        }
        footer={
          isRepositoryEdit
            ? null
            : [
                <Button
                  key="cancel"
                  className={repositoryLayout ? "min-w-[88px]" : undefined}
                  onClick={handleModalClose}
                >
                  {t("common.cancel")}
                </Button>,
                isEditMode || activeTab === "interactive" ? (
                  <Button
                    key="submit"
                    type="primary"
                    className={repositoryLayout ? "min-w-[88px]" : undefined}
                    loading={isSubmitting}
                    onClick={() => handleManualSubmit()}
                    disabled={
                      isEditMode &&
                      (isLoadingEditFiles || Boolean(editFilesError))
                    }
                  >
                    {getConfirmButtonText()}
                  </Button>
                ) : (
                  <Button
                    key="submit"
                    type="primary"
                    className={repositoryLayout ? "min-w-[88px]" : undefined}
                    loading={isSubmitting}
                    onClick={handleUploadSubmit}
                    disabled={
                      !uploadFile ||
                      !uploadExtractedSkillName.trim() ||
                      !uploadIsCreateMode
                    }
                  >
                    {getConfirmButtonText()}
                  </Button>
                ),
              ]
        }
      >
        {isOpen && editingSkill?.skill_id && editingSkill.source !== "official" && (
          <SkillHistory
            key={editingSkill.skill_id}
            id={editingSkill.skill_id}
            loadedId={latestId}
            base={base}
            onEdit={isEditContentReady && !isSubmitting ? (version, data) => {
              catalog.current.baseId = version.id;
              setBase(version);
              form.setFieldValue("description", data.description);
              setSkillTabs([{ path: "SKILL.md", content: data.content }, ...data.files]);
              explicitlyDeletedFilePathsRef.current = new Set();
              setActiveSkillTab("SKILL.md");
              setGroupStep(false);
            } : undefined}
          />
        )}
        {(!repositoryLayout || !isEditMode) && (
          <Tabs
            activeKey={isEditMode ? "interactive" : activeTab}
            onChange={(key) => {
              if (!isEditMode) {
                setActiveTab(key);
              }
            }}
            items={visibleTabItems}
            className="skill-build-tabs shrink-0"
          />
        )}
        {local.dialog}
        {isEditMode && !isEditContentReady ? (
          <div className="flex min-h-0 flex-1 items-center justify-center">
            <Spin spinning={isLoadingEditFiles}>
              {editFilesError ? (
                <p className="text-sm text-red-500">{editFilesError}</p>
              ) : (
                <div className="h-16 w-16" />
              )}
            </Spin>
          </div>
        ) : isRepositoryEdit ? (
          <div className="flex h-full min-h-0 flex-col overflow-y-auto lg:flex-row lg:overflow-hidden">
            <div className={skillChatColumn}>
              <div className="min-h-0 flex-1">{renderChatPanel()}</div>
            </div>
            <section className="flex min-h-[600px] min-w-0 flex-1 flex-col border-t border-border bg-muted/30 lg:min-h-0 lg:border-l lg:border-t-0">
              <SkillConfigurationHeader
                groupStep={showGroupSteps ? showGroupStep : undefined}
                actions={
                  <>
                    {showGroupStep && (
                      <Button
                        disabled={isSubmitting}
                        onClick={() => setGroupStep(false)}
                      >
                        {t("skillCreation.previous")}
                      </Button>
                    )}
                    <Button
                      type="primary"
                      className="min-w-[88px]"
                      loading={closing}
                      disabled={
                        isStreaming ||
                        !local.ready ||
                        isLoadingEditFiles ||
                        Boolean(editFilesError)
                      }
                      onClick={async () => {
                        if (!showGroupSteps || showGroupStep) {
                          await handleModalClose();
                          return;
                        }
                        if (
                          await form
                            .validateFields(["name", "description"])
                            .catch(() => null)
                        ) {
                          setGroupStep(true);
                        }
                      }}
                    >
                      {t(
                        showGroupSteps && !showGroupStep
                          ? "skillCreation.next"
                          : "common.done"
                      )}
                    </Button>
                  </>
                }
              />
              <div className="flex min-h-0 flex-1 flex-col overflow-auto px-4 pb-4">
                {renderDraftPanel()}
              </div>
            </section>
          </div>
        ) : isEditMode || activeTab === "interactive" ? (
          <div
            className={
              repositoryLayout
                ? "grid min-h-0 flex-1 gap-4 lg:h-full lg:grid-cols-[minmax(0,2fr)_minmax(0,3fr)]"
                : "grid min-h-0 flex-1 gap-4 lg:grid-cols-[minmax(0,1fr)_minmax(0,1fr)]"
            }
          >
            {repositoryLayout ? (
              <div className="min-h-[420px] min-w-0 lg:min-h-0">
                {renderChatPanel()}
              </div>
            ) : (
              renderChatPanel()
            )}
            {renderDraftPanel()}
          </div>
        ) : (
          <div className="min-h-0 flex-1">{renderUploadTab()}</div>
        )}
        <style>{`
          .skill-build-info-form:not(.skill-repository-editor-form)
            .ant-form-item-label {
            padding-bottom: 3px !important;
          }

          .skill-build-info-form:not(.skill-repository-editor-form)
            .ant-form-item-label
            > label {
            height: 20px;
            color: #475569;
            font-size: 12px;
            line-height: 20px;
          }

          .expanded-file-editor textarea {
            max-height: 70vh !important;
            overflow-y: auto !important;
            resize: none !important;
          }
        `}</style>
      </Panel>
    </>
  );
}
