// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import { useMemo, useState } from "react";
import type {
  ChangeEvent,
  Dispatch,
  KeyboardEvent,
  MutableRefObject,
  ReactNode,
  SetStateAction,
} from "react";
import type { FormInstance } from "antd";
import { Button, Col, Form, Input, Modal, Row, Select, Tooltip } from "antd";
import {
  Eye,
  FileQuestion as FileQuestionMark,
  FileText,
  Folder,
  Maximize2,
  Pencil,
  X,
} from "lucide-react";
import { useTranslation } from "react-i18next";

import { Can } from "@/components/permission/Can";
import { MarkdownRenderer } from "@/components/common/markdownRenderer";
import SkillFileTree from "./SkillFileTree";
import SkillFileSource from "./SkillFileSource";
import SkillFileEditor, { useFileChanges } from "./SkillFileEditor";
import panel from "./skill-panel.module.css";
import resourcePanel from "@/components/resource/resource-panel.module.css";
import { skillInfoLayout } from "./SkillBasicInfo";
import ResourceTagChips from "@/components/tag/ResourceTagChips";
import type { SkillFileContent, SkillFormData } from "@/types/skill";
import { SkillCodePreview } from "./SkillCodePreview";
import { isCodeFile, resolveLanguageFromPath } from "./skillFileLanguage";

const { TextArea } = Input;
interface SkillDraftPanelProps {
  form: FormInstance<SkillFormData>;
  skillTabs: SkillFileContent[];
  setSkillTabs: Dispatch<SetStateAction<SkillFileContent[]>>;
  onFileDeleted?: (path: string) => void;
  onFileRenamed?: (fromPath: string, toPath: string) => void;
  activeSkillTab: string;
  setActiveSkillTab: Dispatch<SetStateAction<string>>;
  isActiveFileLoading?: boolean;
  onRetryFile?: (path: string) => void;
  isStreaming?: boolean;
  readOnly?: boolean;
  repositoryLayout?: boolean;
  repositoryEditor?: boolean;
  savedRevision?: number;
  onDraftFieldsChange?: () => void;
  savingFiles?: boolean;
  onSaveFiles?: () => Promise<boolean | undefined>;
  showRepositoryGroups?: boolean;
  repositoryGroupSettings?: ReactNode;
  repositoryBasicInfo?: ReactNode;
  onNameChange?: (event: ChangeEvent<HTMLInputElement>) => void;
  textareaRefs?: MutableRefObject<Record<string, unknown>>;
  shouldAutoScrollRef?: MutableRefObject<Record<string, boolean>>;
  onTextareaScroll?: (tabPath: string) => void;
  groupSelectOptions?: Array<{ label: string; value: number }>;
  groupNamesById?: Map<number, string>;
  canEditGroupSettings?: boolean;
  tagResourceId?: string;
  tagPreviewRefreshKey?: number;
  onAssignTags?: () => void;
  canAssignTags?: boolean;
  className?: string;
}

export default function SkillDraftPanel({
  form,
  skillTabs,
  setSkillTabs,
  onFileDeleted,
  onFileRenamed,
  activeSkillTab,
  setActiveSkillTab,
  isActiveFileLoading = false,
  onRetryFile,
  isStreaming = false,
  readOnly = false,
  repositoryLayout = false,
  repositoryEditor = false,
  savedRevision,
  onDraftFieldsChange,
  savingFiles = false,
  onSaveFiles,
  showRepositoryGroups = false,
  repositoryGroupSettings,
  repositoryBasicInfo,
  onNameChange,
  textareaRefs,
  shouldAutoScrollRef,
  onTextareaScroll,
  groupSelectOptions = [],
  groupNamesById = new Map(),
  canEditGroupSettings = true,
  tagResourceId,
  tagPreviewRefreshKey,
  onAssignTags,
  canAssignTags = false,
  className,
}: SkillDraftPanelProps) {
  const { t } = useTranslation("common");
  const [editingTabKey, setEditingTabKey] = useState<string | null>(null);
  const [editingTabName, setEditingTabName] = useState("");
  const [expandedEditorPath, setExpandedEditorPath] = useState("");
  const [expandedEditorContent, setExpandedEditorContent] = useState("");
  const [sourceEditorPath, setSourceEditorPath] = useState("");
  const [fileSearch, setFileSearch] = useState("");

  const visibleSkillTabs = useMemo(() => {
    const seen = new Set<string>();
    return skillTabs.filter(({ path }) => {
      if (seen.has(path)) return false;
      seen.add(path);
      return true;
    });
  }, [skillTabs]);
  const fileSearchTerm = fileSearch.trim().toLowerCase();
  const listedSkillTabs =
    repositoryLayout && fileSearchTerm
      ? visibleSkillTabs.filter((tab) =>
          tab.path.toLowerCase().includes(fileSearchTerm)
        )
      : visibleSkillTabs;
  const activeFile =
    visibleSkillTabs.find((tab) => tab.path === activeSkillTab) ||
    visibleSkillTabs[0];
  const activeFileIsMarkdown =
    activeFile?.path.toLowerCase().endsWith(".md") ?? false;
  const activeFileUnavailable =
    activeFile?.status === "unsupported" || activeFile?.status === "read_error";
  const isEditingActiveFile = sourceEditorPath === activeFile?.path;
  const activeFileIsPreviewable =
    !!activeFile && !activeFileIsMarkdown && !activeFileUnavailable;
  const activeFileLanguage = activeFile
    ? resolveLanguageFromPath(activeFile.path)
    : null;
  const showMarkdownPreview =
    readOnly && activeFileIsMarkdown && !activeFileUnavailable;
  const showCodePreview =
    !repositoryEditor &&
    !showMarkdownPreview &&
    activeFileIsPreviewable &&
    (readOnly || isStreaming || !isEditingActiveFile);
  const canEditFiles = !readOnly && !isStreaming && !savingFiles;
  const changes = useFileChanges(savedRevision);
  const saveFiles = async () => {
    if (canEditFiles && (await onSaveFiles?.())) changes.saved();
  };
  const renderEditor = (file: SkillFileContent) => (
    <SkillFileEditor
      key={file.path}
      content={file.content}
      disabled={!canEditFiles}
      onSave={saveFiles}
      onChange={(content) => {
        changes.markChange(file.path, file.content, content);
        setSkillTabs((prev) =>
          prev.map((tab) =>
            tab.path === file.path ? { ...tab, content } : tab
          )
        );
      }}
    />
  );
  const expandedFile = visibleSkillTabs.find(
    (tab) => tab.path === expandedEditorPath
  );
  const expandedEditorIsPreview =
    readOnly ||
    (!repositoryEditor &&
      !expandedEditorPath.toLowerCase().endsWith(".md") &&
      sourceEditorPath !== expandedEditorPath);

  const handleSkillDirectiveClick = (path: string) => {
    const targetFile = visibleSkillTabs.find((tab) => tab.path === path);
    if (!targetFile) return;
    setActiveSkillTab(targetFile.path);
    setSourceEditorPath("");
    setExpandedEditorPath("");
    setExpandedEditorContent("");
  };

  const renameTab = (fromPath: string | null, toPath: string) => {
    if (!fromPath || !toPath.trim()) return;
    const nextPath = toPath.trim();
    if (nextPath === fromPath) return;
    setSkillTabs((prev) =>
      prev.map((tab) =>
        tab.path === fromPath ? { ...tab, path: nextPath } : tab
      )
    );
    onFileRenamed?.(fromPath, nextPath);
    if (activeSkillTab === fromPath) {
      setActiveSkillTab(nextPath);
    }
  };

  const renderFileActions = (tab: SkillFileContent) => {
    if (
      !canEditFiles ||
      tab.path === "SKILL.md" ||
      tab.status === "unsupported" ||
      tab.status === "read_error"
    )
      return null;
    return (
      <span className="hidden shrink-0 items-center gap-1 group-hover/file:flex group-focus-within/file:flex">
        <button
          type="button"
          className="rounded p-0.5 hover:bg-slate-200"
          onClick={(e) => {
            e.stopPropagation();
            setEditingTabKey(tab.path);
            setEditingTabName(tab.path);
          }}
          title="Rename"
        >
          <Pencil size={12} />
        </button>
        <button
          type="button"
          className="rounded p-0.5 hover:bg-slate-200"
          onClick={(e) => {
            e.stopPropagation();
            const newTabs = skillTabs.filter((item) => item.path !== tab.path);
            setSkillTabs(newTabs);
            onFileDeleted?.(tab.path);
            if (activeSkillTab === tab.path) {
              setActiveSkillTab(newTabs[0]?.path || "");
            }
          }}
          title="Delete"
        >
          <X size={12} />
        </button>
      </span>
    );
  };

  const handleFileRowKeyDown = (
    event: KeyboardEvent<HTMLDivElement>,
    path: string
  ) => {
    if (
      event.target === event.currentTarget &&
      (event.key === "Enter" || event.key === " ")
    ) {
      event.preventDefault();
      setActiveSkillTab(path);
    }
  };

  const renderFileName = (tab: SkillFileContent, displayName: string) => {
    if (editingTabKey !== tab.path) {
      return (
        <span
          className={`min-w-0 flex-1 truncate ${
            tab.status === "read_error" ? "text-red-500" : ""
          }`}
        >
          {displayName}
        </span>
      );
    }

    return (
      <input
        className="min-w-0 flex-1 rounded border border-blue-400 px-1 py-0.5 text-xs"
        value={editingTabName}
        autoFocus
        onChange={(e) => setEditingTabName(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === "Enter") {
            e.preventDefault();
            e.stopPropagation();
            renameTab(editingTabKey, editingTabName);
            setEditingTabKey(null);
            setEditingTabName("");
          } else if (e.key === "Escape") {
            e.stopPropagation();
            setEditingTabKey(null);
            setEditingTabName("");
          }
        }}
        onBlur={() => {
          renameTab(editingTabKey, editingTabName);
          setEditingTabKey(null);
          setEditingTabName("");
        }}
        onClick={(e) => e.stopPropagation()}
      />
    );
  };

  const renderTags = () =>
    tagResourceId ? (
      <Form.Item
        label={t("skillManagement.form.tags")}
        style={repositoryEditor ? undefined : { marginBottom: 10 }}
      >
        <div className="flex min-w-0 items-center gap-2">
          <div className="min-w-0 flex-1 overflow-hidden whitespace-nowrap">
            <ResourceTagChips
              resourceType="skill"
              resourceId={tagResourceId}
              max={4}
              refreshKey={tagPreviewRefreshKey}
              singleLine
            />
          </div>
          {canAssignTags && onAssignTags ? (
            <Button type="link" size="small" onClick={onAssignTags}>
              {t("tagManagement.action.editTags")}
            </Button>
          ) : null}
        </div>
      </Form.Item>
    ) : null;

  return (
    <div
      className={`flex min-h-0 flex-col ${repositoryEditor ? (showRepositoryGroups ? "" : resourcePanel.editSection) : repositoryLayout ? "gap-6" : "h-full gap-2 overflow-hidden"} ${className || ""}`}
    >
      <div
        className={
          repositoryEditor
            ? showRepositoryGroups
              ? "min-h-0 flex-1 overflow-y-auto"
              : "shrink-0 max-h-[55%] overflow-y-auto"
            : "shrink-0 rounded-2xl border border-slate-200 bg-white px-5 pb-2 pt-3 shadow-sm"
        }
      >
        <Form
          form={form}
          onValuesChange={onDraftFieldsChange}
          {...(repositoryBasicInfo && !showRepositoryGroups
            ? skillInfoLayout
            : { layout: "vertical" as const })}
          className={`skill-build-info-form ${repositoryEditor ? `skill-repository-editor-form ${resourcePanel.editForm}` : ""}`}
          initialValues={{
            source: "custom",
            tags: [],
          }}
          disabled={readOnly || savingFiles}
        >
          {repositoryBasicInfo ? (
            <div hidden={showRepositoryGroups}>
              <Form.Item name="source" hidden>
                <Input type="hidden" />
              </Form.Item>
              {repositoryBasicInfo}
            </div>
          ) : (
            <div hidden={showRepositoryGroups}>
              <Row gutter={16}>
                <Col span={readOnly ? 12 : 24}>
                  <Form.Item
                    name="name"
                    label={t("skillManagement.form.name")}
                    style={repositoryEditor ? undefined : { marginBottom: 10 }}
                    rules={[
                      {
                        required: true,
                        message: t("skillManagement.form.nameRequired"),
                      },
                    ]}
                  >
                    <Input
                      onChange={onNameChange}
                      placeholder={t("skillManagement.form.namePlaceholder")}
                      allowClear={!readOnly}
                      readOnly={readOnly}
                    />
                  </Form.Item>
                </Col>
                <Col span={readOnly ? 12 : 0}>
                  <Form.Item
                    name="source"
                    hidden={!readOnly}
                    label={
                      readOnly ? t("skillManagement.form.source") : undefined
                    }
                    style={{ marginBottom: 10 }}
                  >
                    {readOnly ? (
                      <Select
                        labelRender={({ label, value }) => {
                          if (value === "official" || value === "官方") {
                            return t("skillPool.group.official");
                          }
                          if (value === "custom" || value === "自定义") {
                            return t("skillPool.group.custom");
                          }
                          return label ?? value;
                        }}
                      />
                    ) : (
                      <Input type="hidden" />
                    )}
                  </Form.Item>
                </Col>
              </Row>

              {!readOnly && !repositoryEditor ? (
                <Can permission="group:read">
                  <Row gutter={16}>
                    <Col span={12}>
                      <Form.Item
                        name="group_ids"
                        label={t("agent.userGroup")}
                        style={
                          repositoryEditor ? undefined : { marginBottom: 10 }
                        }
                      >
                        <Select
                          mode="multiple"
                          placeholder={t("agent.userGroup")}
                          options={groupSelectOptions}
                          allowClear
                          disabled={!canEditGroupSettings}
                          showSearch={canEditGroupSettings}
                          labelRender={({ label, value }) =>
                            groupNamesById.get(Number(value)) ?? label
                          }
                        />
                      </Form.Item>
                    </Col>
                    <Col span={12}>
                      <Form.Item
                        name="ingroup_permission"
                        label={t("tenantResources.knowledgeBase.permission")}
                        style={
                          repositoryEditor ? undefined : { marginBottom: 10 }
                        }
                      >
                        <Select
                          placeholder={t(
                            "tenantResources.knowledgeBase.permission"
                          )}
                          disabled={!canEditGroupSettings}
                          options={[
                            {
                              value: "EDIT",
                              label: t(
                                "tenantResources.knowledgeBase.permission.EDIT"
                              ),
                            },
                            {
                              value: "READ_ONLY",
                              label: t(
                                "tenantResources.knowledgeBase.permission.READ_ONLY"
                              ),
                            },
                            {
                              value: "PRIVATE",
                              label: t(
                                "tenantResources.knowledgeBase.permission.PRIVATE"
                              ),
                            },
                          ]}
                        />
                      </Form.Item>
                    </Col>
                  </Row>
                </Can>
              ) : null}

              <Form.Item
                name="description"
                label={t("skillManagement.form.description")}
                style={repositoryEditor ? undefined : { marginBottom: 10 }}
                rules={[
                  {
                    required: true,
                    message: t("skillManagement.form.descriptionRequired"),
                  },
                ]}
              >
                <TextArea
                  rows={repositoryEditor ? 4 : 2}
                  showCount={repositoryEditor}
                  count={repositoryEditor ? { max: 1000 } : undefined}
                  placeholder={t("skillManagement.form.descriptionPlaceholder")}
                  readOnly={readOnly}
                  style={repositoryEditor ? undefined : { resize: "none" }}
                />
              </Form.Item>
              {renderTags()}
            </div>
          )}
          {repositoryGroupSettings}
        </Form>
      </div>

      <div
        className={`${showRepositoryGroups ? "hidden" : "flex"} flex-col ${repositoryEditor ? "min-h-0 flex-1" : repositoryLayout ? "min-h-[692px] flex-1" : readOnly ? "min-h-[300px] flex-1" : "min-h-0 flex-1"}`}
      >
        {repositoryEditor && (
          <h3 className="mb-2 text-body-2 font-semibold">
            {t("skillRepository.detail.skillFiles")}
          </h3>
        )}
        <div
          className={
            repositoryEditor
              ? `${panel.panel} min-h-0 flex-1`
              : "flex min-h-0 flex-1 overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-sm"
          }
        >
          {!readOnly ? (
            <SkillFileTree
              files={visibleSkillTabs}
              activePath={activeFile?.path}
              disabled={!canEditFiles}
              onAdd={(file) => {
                setSkillTabs((prev) => [...prev, file]);
                if (shouldAutoScrollRef)
                  shouldAutoScrollRef.current[file.path] = true;
              }}
              onSelect={(path) => {
                setActiveSkillTab(path);
                setSourceEditorPath("");
              }}
              renderFileTitle={(file, name) => (
                <span
                  className="group/file flex min-w-0 items-center gap-2"
                  title={file.path}
                >
                  {file.status === "unsupported" ||
                  file.status === "read_error" ? (
                    <FileQuestionMark
                      size={15}
                      className="shrink-0 text-muted-foreground"
                    />
                  ) : (
                    <FileText size={15} className="shrink-0 text-primary" />
                  )}
                  {renderFileName(file, name)}
                  {renderFileActions(file)}
                </span>
              )}
            />
          ) : (
            <div
              className={
                repositoryLayout
                  ? "flex w-[234px] max-w-[40%] shrink-0 flex-col gap-3 border-r border-[#191919]/8 bg-white p-3"
                  : "flex w-[28%] min-w-[140px] shrink-0 flex-col border-r border-slate-200 bg-slate-50/60"
              }
            >
              <div className="flex h-11 items-center justify-between border-b border-slate-200 px-3">
                <span className="text-sm font-medium text-slate-700">
                  {t("skillManagement.detail.file")}
                </span>
              </div>
              {repositoryLayout && (
                <Input
                  allowClear
                  aria-label={t("resourceCenter.search")}
                  placeholder={t("resourceCenter.search")}
                  value={fileSearch}
                  onChange={(event) => setFileSearch(event.target.value)}
                />
              )}
              <div className="custom-scrollbar min-h-0 flex-1 overflow-y-auto py-2">
                {listedSkillTabs
                  .filter((tab) => !tab.path.includes("/"))
                  .map((tab) => (
                    <div
                      key={tab.path}
                      role="button"
                      tabIndex={0}
                      className={`group/file mx-2 flex h-9 cursor-pointer items-center gap-2 rounded-lg px-2 transition-colors ${repositoryEditor ? "text-body-2" : "text-xs"} ${
                        activeSkillTab === tab.path
                          ? "bg-primary/10 text-primary"
                          : "text-muted-foreground hover:bg-muted"
                      }`}
                      onClick={() => {
                        setActiveSkillTab(tab.path);
                        setSourceEditorPath("");
                      }}
                      onKeyDown={(event) =>
                        handleFileRowKeyDown(event, tab.path)
                      }
                    >
                      {tab.status === "unsupported" ||
                      tab.status === "read_error" ? (
                        <FileQuestionMark
                          size={15}
                          className={`shrink-0 ${
                            tab.status === "read_error"
                              ? "text-red-500"
                              : "text-slate-400"
                          }`}
                        />
                      ) : (
                        <FileText size={15} className="shrink-0" />
                      )}
                      {renderFileName(tab, tab.path)}
                    </div>
                  ))}
                {Array.from(
                  new Set(
                    listedSkillTabs
                      .filter((tab) => tab.path.includes("/"))
                      .map((tab) => tab.path.split("/")[0])
                  )
                ).map((folderName) => (
                  <div key={folderName}>
                    <div className="mx-2 mt-1 flex h-8 items-center gap-2 rounded-lg px-2 text-xs font-normal text-slate-500">
                      <Folder size={15} className="shrink-0 text-amber-500" />
                      <span className="min-w-0 flex-1 truncate">
                        {folderName}
                      </span>
                    </div>
                    {listedSkillTabs
                      .filter((tab) => tab.path.startsWith(`${folderName}/`))
                      .map((tab) => (
                        <div
                          key={tab.path}
                          role="button"
                          tabIndex={0}
                          className={`group/file mx-2 flex h-9 cursor-pointer items-center gap-2 rounded-lg pl-7 pr-2 transition-colors ${repositoryEditor ? "text-body-2" : "text-xs"} ${
                            activeSkillTab === tab.path
                              ? "bg-primary/10 text-primary"
                              : "text-muted-foreground hover:bg-muted"
                          }`}
                          onClick={() => {
                            setActiveSkillTab(tab.path);
                            setSourceEditorPath("");
                          }}
                          onKeyDown={(event) =>
                            handleFileRowKeyDown(event, tab.path)
                          }
                        >
                          {tab.status === "unsupported" ||
                          tab.status === "read_error" ? (
                            <FileQuestionMark
                              size={15}
                              className={`shrink-0 ${
                                tab.status === "read_error"
                                  ? "text-red-500"
                                  : "text-slate-400"
                              }`}
                            />
                          ) : (
                            <FileText size={15} className="shrink-0" />
                          )}
                          {renderFileName(
                            tab,
                            tab.path.slice(folderName.length + 1)
                          )}
                        </div>
                      ))}
                  </div>
                ))}
              </div>
            </div>
          )}
          {activeFile ? (
            <div
              className={`flex min-w-0 flex-1 flex-col ${repositoryLayout ? "bg-[#191919]/3 text-[#191919]" : ""}`}
            >
              <div
                className={
                  repositoryEditor
                    ? panel.toolbar
                    : `flex shrink-0 items-center justify-between border-b px-4 text-sm font-medium ${repositoryLayout ? "h-[52px] border-[#191919]/8 bg-white py-2 text-[#191919]" : "h-11 border-slate-200 text-slate-700"}`
                }
              >
                <span className="min-w-0 flex-1 truncate">
                  {repositoryEditor &&
                    changes.originals.has(activeFile.path) && (
                      <span
                        className="text-primary"
                        aria-label={t("skillCreation.modified")}
                      >
                        ●{" "}
                      </span>
                    )}
                  {activeFile.path}
                </span>
                {repositoryEditor && activeFile.path === "SKILL.md" && (
                  <span className="rounded bg-primary/10 px-1.5 text-body-1 text-primary">
                    {t("skillRepository.detail.entryFile")}
                  </span>
                )}
                {!repositoryEditor &&
                  !activeFileIsMarkdown &&
                  !activeFileUnavailable &&
                  canEditFiles && (
                    <Tooltip
                      title={t(
                        isEditingActiveFile ? "common.preview" : "common.edit"
                      )}
                    >
                      <Button
                        type="text"
                        size="small"
                        icon={
                          isEditingActiveFile ? (
                            <Eye size={15} />
                          ) : (
                            <Pencil size={15} />
                          )
                        }
                        aria-label={t(
                          isEditingActiveFile ? "common.preview" : "common.edit"
                        )}
                        aria-pressed={isEditingActiveFile}
                        onClick={() =>
                          setSourceEditorPath(
                            isEditingActiveFile ? "" : activeFile.path
                          )
                        }
                      />
                    </Tooltip>
                  )}
                {!isActiveFileLoading && !activeFileUnavailable ? (
                  <Tooltip title={t("skillManagement.detail.expand")}>
                    <Button
                      type="text"
                      size="small"
                      icon={<Maximize2 size={15} />}
                      onClick={() => {
                        setExpandedEditorPath(activeFile.path);
                        setExpandedEditorContent(activeFile.content);
                      }}
                    />
                  </Tooltip>
                ) : null}
              </div>
              {isActiveFileLoading ? (
                <div
                  role="status"
                  className="flex min-h-0 flex-1 items-center justify-center px-6 text-center text-sm text-slate-500"
                >
                  {t("common.loading")}
                </div>
              ) : activeFileUnavailable ? (
                <div className="flex min-h-0 flex-1 flex-col items-center justify-center gap-2 px-6 text-center text-sm text-slate-500">
                  {t(
                    activeFile.status === "read_error"
                      ? "skillManagement.detail.fileReadFailed"
                      : "skillManagement.detail.filePreviewUnsupported"
                  )}
                  {activeFile.status === "read_error" && onRetryFile ? (
                    <Button
                      type="link"
                      size="small"
                      onClick={() => onRetryFile(activeFile.path)}
                    >
                      {t("common.retry")}
                    </Button>
                  ) : null}
                </div>
              ) : showMarkdownPreview ? (
                <div className="custom-scrollbar min-h-0 flex-1 overflow-y-auto px-5 py-4">
                  <MarkdownRenderer
                    content={activeFile.content}
                    enableSkillDirectives
                    onSkillDirectiveClick={handleSkillDirectiveClick}
                  />
                </div>
              ) : showCodePreview ? (
                <div className="custom-scrollbar min-h-0 flex-1 overflow-auto p-3">
                  <SkillCodePreview
                    code={activeFile.content}
                    language={resolveLanguageFromPath(activeFile.path)}
                    isStreaming={isStreaming}
                  />
                </div>
              ) : repositoryEditor && !readOnly && !isStreaming ? (
                renderEditor(activeFile)
              ) : repositoryEditor && !isStreaming ? (
                <div className="min-h-0 flex-1 overflow-auto">
                  <SkillFileSource content={activeFile.content} />
                </div>
              ) : (
                <TextArea
                  className="min-h-0 flex-1 rounded-none border-0 font-mono text-xs shadow-none focus:border-0 focus:shadow-none"
                  placeholder={
                    isStreaming ? "" : `${activeFile.path} content...`
                  }
                  value={activeFile.content}
                  disabled={isStreaming}
                  readOnly={readOnly}
                  style={{ resize: "none" }}
                  ref={(el) => {
                    if (!textareaRefs) return;
                    textareaRefs.current[activeFile.path] = el;
                    if (
                      el &&
                      shouldAutoScrollRef &&
                      shouldAutoScrollRef.current[activeFile.path] === undefined
                    ) {
                      shouldAutoScrollRef.current[activeFile.path] = true;
                    }
                  }}
                  onScroll={() => onTextareaScroll?.(activeFile.path)}
                  onChange={(e) => {
                    if (isStreaming || readOnly) return;
                    setSkillTabs((prev) =>
                      prev.map((tab) =>
                        tab.path === activeFile.path
                          ? { ...tab, content: e.target.value }
                          : tab
                      )
                    );
                  }}
                />
              )}
            </div>
          ) : null}
        </div>
      </div>

      <Modal
        title={expandedEditorPath}
        open={Boolean(expandedEditorPath)}
        onCancel={() => {
          setExpandedEditorPath("");
          setExpandedEditorContent("");
        }}
        centered
        width="min(960px, calc(100vw - 48px))"
        className="expanded-file-editor"
        styles={{ body: { padding: 0 } }}
        footer={
          expandedEditorIsPreview || repositoryEditor
            ? null
            : [
                <Button
                  key="cancel-expanded-editor"
                  onClick={() => {
                    setExpandedEditorPath("");
                    setExpandedEditorContent("");
                  }}
                >
                  {t("common.cancel")}
                </Button>,
                <Button
                  key="save-expanded-editor"
                  type="primary"
                  disabled={isStreaming}
                  onClick={() => {
                    setSkillTabs((prev) =>
                      prev.map((tab) =>
                        tab.path === expandedEditorPath
                          ? { ...tab, content: expandedEditorContent }
                          : tab
                      )
                    );
                    setExpandedEditorPath("");
                    setExpandedEditorContent("");
                  }}
                >
                  {t("common.save")}
                </Button>,
              ]
        }
      >
        {repositoryEditor && expandedFile && !expandedEditorIsPreview ? (
          <div className="h-[70vh]">{renderEditor(expandedFile)}</div>
        ) : expandedEditorIsPreview &&
          expandedEditorPath.toLowerCase().endsWith(".md") ? (
          <div className="max-h-[70vh] overflow-y-auto p-6">
            <MarkdownRenderer
              content={expandedEditorContent}
              enableSkillDirectives
              onSkillDirectiveClick={handleSkillDirectiveClick}
            />
          </div>
        ) : expandedEditorIsPreview && isCodeFile(expandedEditorPath) ? (
          <div className="max-h-[70vh] overflow-auto p-4">
            <SkillCodePreview
              code={expandedEditorContent}
              language={resolveLanguageFromPath(expandedEditorPath)}
              isStreaming={isStreaming}
            />
          </div>
        ) : (
          <TextArea
            value={expandedEditorContent}
            disabled={isStreaming}
            readOnly={readOnly}
            autoSize={{ minRows: 16, maxRows: 32 }}
            className="rounded-none border-0 font-mono text-sm shadow-none focus:border-0 focus:shadow-none"
            style={{ resize: "none" }}
            onChange={(e) => {
              if (readOnly) return;
              setExpandedEditorContent(e.target.value);
            }}
          />
        )}
      </Modal>
    </div>
  );
}
