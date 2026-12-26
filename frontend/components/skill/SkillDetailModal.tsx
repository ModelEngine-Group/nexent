// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import { useEffect, useRef, useState } from "react";
import { Alert, Button, Drawer, Form, Modal, Spin } from "antd";
import { useTranslation } from "react-i18next";

import { ResourceGrantField } from "@/components/common/resource-grant/ResourceGrantField";
import { Skill } from "@/types/agentConfig";
import type {
  SkillFileContent,
  SkillFileNode,
  SkillFormData,
} from "@/types/skill";
import {
  fetchSkillById,
  fetchSkillFileContent,
  fetchSkillFiles,
  SkillFilesAccessDeniedError,
} from "@/services/agentConfigService";
import { normalizeSkillFiles } from "@/lib/skillFileUtils";
import log from "@/lib/logger";
import SkillDraftPanel from "./SkillDraftPanel";
import SkillReadOnlyDetail from "./SkillReadOnlyDetail";
import SkillHistory from "./SkillHistory";
import SkillPanelTitle, { skillDrawerHeader } from "./SkillPanelTitle";
import { RESOURCE_REPOSITORY_DETAIL_DRAWER_WIDTH } from "@/const/resourceRepository";

const OFFICIAL_SOURCES = new Set(["official", "\u5b98\u65b9"]);

interface SkillDetailModalProps {
  skill: Skill | null;
  open: boolean;
  onClose: () => void;
  zIndex?: number;
  maskClosable?: boolean;
  repositoryLayout?: boolean;
  bindingAction?: React.ReactNode;
  exportAction?: React.ReactNode;
}

const GUIDE_PATH = "SKILL.md";

export default function SkillDetailModal({
  skill,
  open,
  onClose,
  zIndex = 1000,
  maskClosable = true,
  repositoryLayout = false,
  bindingAction,
  exportAction,
}: SkillDetailModalProps) {
  const { t } = useTranslation("common");

  const content =
    open && skill ? (
      <SkillDetailContent
        key={JSON.stringify([skill.tenant_id, skill.skill_id, skill.name])}
        skill={skill}
        repositoryLayout={repositoryLayout}
      />
    ) : null;
  if (repositoryLayout) {
    return (
      <Drawer
        open={open}
        onClose={onClose}
        placement="right"
        size={`min(${RESOURCE_REPOSITORY_DETAIL_DRAWER_WIDTH}px, 100vw)`}
        title={
          <SkillPanelTitle
            name={skill?.name || t("skillManagement.detail.title")}
            tags={skill?.tags}
          />
        }
        closable={{ placement: "end", "aria-label": t("common.close") }}
        zIndex={zIndex}
        mask={{ closable: maskClosable }}
        destroyOnHidden
        styles={{ header: skillDrawerHeader }}
        extra={exportAction}
        footer={
          <div className="flex justify-end gap-2">
            <Button className="min-w-[88px]" onClick={onClose}>
              {t("common.cancel")}
            </Button>
            <Button className="min-w-[88px]" type="primary" onClick={onClose}>
              {t("common.confirm")}
            </Button>
          </div>
        }
      >
        {open && skill?.skill_id && !OFFICIAL_SOURCES.has(skill.source ?? "") && (
          <SkillHistory id={skill.skill_id} key={skill.skill_id} />
        )}
        {content}
      </Drawer>
    );
  }

  // Allow the preview to unmount even during the dialog's closing animation.
  return (
    <Modal
      title={
        <>
          {t("skillManagement.detail.title")}
          {bindingAction}
        </>
      }
      open={open}
      forceRender
      onCancel={onClose}
      footer={null}
      width={820}
      zIndex={zIndex}
      mask={{ closable: maskClosable }}
      className="skill-detail-modal"
      styles={{
        body: {
          height: 620,
          maxHeight: "75vh",
          overflow: "hidden",
        },
      }}
    >
      {content}
    </Modal>
  );
}

function SkillDetailContent({
  skill,
  repositoryLayout,
}: {
  skill: Skill;
  repositoryLayout: boolean;
}) {
  const { t } = useTranslation("common");
  const [form] = Form.useForm<SkillFormData>();
  const [summary] = useState(skill);
  const [detail, setDetail] = useState(summary);
  const [skillTabs, setSkillTabs] = useState<SkillFileContent[]>([
    { path: GUIDE_PATH, content: summary.content || "", status: "readable" },
  ]);
  const [activeSkillTab, setActiveSkillTab] = useState(GUIDE_PATH);
  const [loading, setLoading] = useState(true);
  const [fileTreeError, setFileTreeError] = useState<Error | null>(null);
  const inFlightPaths = useRef(new Set<string>());
  const skillName = detail.name?.trim() || summary.name;
  const tenantId = detail.tenant_id ?? summary.tenant_id;
  const activeFile = skillTabs.find((tab) => tab.path === activeSkillTab);
  const pendingPath =
    activeFile && activeFile.status === undefined ? activeFile.path : undefined;

  useEffect(() => {
    form.setFieldsValue({
      name: skillName,
      description: detail.description || "",
      source: formatSource(detail.source, t),
      tags: Array.isArray(detail.tags) ? detail.tags : [],
      content: detail.content || "",
    });
  }, [detail, form, skillName, t]);

  useEffect(() => {
    let cancelled = false;
    const loadFiles = async () => {
      try {
        const detailResult = await fetchSkillById(
          summary.skill_id,
          summary.tenant_id,
          true
        );
        if (cancelled) return;
        const current =
          detailResult.success && detailResult.data
            ? detailResult.data
            : summary;
        const name = current.name?.trim() || summary.name;
        const guide: SkillFileContent = {
          path: GUIDE_PATH,
          content: current.content || "",
          status: "readable",
        };
        setDetail(current);
        if (current.latest_release) {
          setSkillTabs([guide, ...current.latest_release.files]);
          return;
        }
        setSkillTabs([guide]);

        const files = await fetchSkillFiles(name);
        if (cancelled) return;
        const tabs = flattenSkillFiles(normalizeSkillFiles(files), name);
        const guideTab =
          tabs.find((tab) => tab.path === GUIDE_PATH) ??
          tabs.find((tab) => tab.path.toLowerCase() === "skill.md") ??
          guide;
        setSkillTabs([
          guideTab,
          ...tabs
            .filter((tab) => tab !== guideTab)
            .sort((a, b) => a.path.localeCompare(b.path)),
        ]);
        setActiveSkillTab(guideTab.path);
      } catch (error) {
        if (cancelled) return;
        if (!(error instanceof SkillFilesAccessDeniedError)) {
          log.error("Failed to load skill files:", error);
        }
        setFileTreeError(
          error instanceof SkillFilesAccessDeniedError ? error : new Error()
        );
      } finally {
        if (!cancelled) {
          setLoading(false);
        }
      }
    };

    void loadFiles();

    return () => {
      cancelled = true;
    };
  }, [summary]);

  useEffect(() => {
    if (!pendingPath || !skillName) return;
    const inFlight = inFlightPaths.current;
    if (inFlight.has(pendingPath)) return;
    inFlight.add(pendingPath);

    const loadFile = async () => {
      let file: SkillFileContent;
      try {
        const result = await fetchSkillFileContent(skillName, pendingPath);
        file = { path: pendingPath, ...result };
      } catch (error) {
        log.error("Failed to load skill file content:", error);
        file = { path: pendingPath, content: "", status: "read_error" };
      }
      inFlight.delete(pendingPath);
      setSkillTabs((tabs) =>
        tabs.map((tab) => (tab.path === pendingPath ? file : tab))
      );
    };

    void loadFile();
  }, [pendingPath, skillName]);

  const retryFile = (path: string) => {
    setSkillTabs((tabs) =>
      tabs.map((tab) =>
        tab.path === path ? { ...tab, status: undefined } : tab
      )
    );
  };

  return (
    <div className="flex h-full min-h-0 flex-col gap-3">
      {fileTreeError ? (
        <Alert
          type="warning"
          showIcon
          title={
            fileTreeError instanceof SkillFilesAccessDeniedError
              ? fileTreeError.message
              : t("skillManagement.detail.noFiles")
          }
        />
      ) : null}
      <Spin
        spinning={loading}
        classNames={{ root: "min-h-0 flex-1", container: "h-full" }}
      >
        <div className={repositoryLayout ? "flex h-full flex-col overflow-y-auto" : "h-full"}>
          {repositoryLayout ? (
            <SkillReadOnlyDetail
              source={formatSource(detail.source, t)}
              tags={detail.tags ?? []}
              description={detail.description || ""}
              files={skillTabs}
              sourcePreview
              showFileActions
              selectedFilePath={activeSkillTab}
              onSelectFile={setActiveSkillTab}
              isFileLoading={!!pendingPath}
              onRetryFile={retryFile}
            />
          ) : (
            <SkillDraftPanel
              form={form}
              skillTabs={skillTabs}
              setSkillTabs={setSkillTabs}
              activeSkillTab={activeSkillTab}
              setActiveSkillTab={setActiveSkillTab}
              isActiveFileLoading={!!pendingPath}
              onRetryFile={retryFile}
            readOnly
            grantField={
              tenantId && summary.skill_id != null ? (
                <ResourceGrantField
                  resourceType="skill"
                  resourceId={String(summary.skill_id)}
                  tenantId={tenantId}
                />
              ) : undefined
            }
            />
          )}
        </div>
      </Spin>
    </div>
  );
}

function formatSource(source: string | undefined, t: (key: string) => string) {
  const raw = (source || "").trim();
  if (!raw) return "-";
  if (raw === "official") return t("skillPool.group.official");
  if (raw === "repository") return t("workbench.controls.repository");
  if (raw === "custom" || raw === "\u81ea\u5b9a\u4e49")
    return t("skillPool.group.custom");
  return raw;
}

function flattenSkillFiles(nodes: SkillFileNode[], skillName: string) {
  const tabs: SkillFileContent[] = [];

  const walk = (items: SkillFileNode[], parentPath = "") => {
    items.forEach((item) => {
      const isRootSkillDir =
        !parentPath && item.type === "directory" && item.name === skillName;
      const path = isRootSkillDir
        ? ""
        : parentPath
          ? `${parentPath}/${item.name}`
          : item.name;

      if (item.type === "file") {
        tabs.push({
          path,
          content: "",
          status:
            item.preview_status === "unsupported" ? "unsupported" : undefined,
        });
        return;
      }

      if (item.children?.length) {
        walk(item.children, path);
      }
    });
  };

  walk(nodes);
  return tabs;
}
