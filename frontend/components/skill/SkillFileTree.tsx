// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import { useMemo, useRef, useState, type ReactNode } from "react";
import { Button, Input, Modal, Tree, type InputRef } from "antd";
import { Plus, Search } from "lucide-react";
import { useTranslation } from "react-i18next";
import { getFileExtension } from "./skillFileLanguage";
import { buildSkillDetailTree } from "@/lib/skillDetailFiles";
import { isValidSkillDraftPath } from "@/lib/skillCreationDraft";
import type { SkillFileContent } from "@/types/skill";
import SkillFileTreeTitle from "./SkillFileTreeTitle";
import panel from "./skill-panel.module.css";

export default function SkillFileTree({
  files,
  activePath,
  disabled,
  onSelect,
  onAdd,
  renderFileTitle,
}: {
  files: SkillFileContent[];
  activePath?: string;
  disabled: boolean;
  onSelect: (path: string) => void;
  onAdd: (file: SkillFileContent) => void;
  renderFileTitle?: (file: SkillFileContent, name: string) => ReactNode;
}) {
  const { t } = useTranslation("common");
  const [search, setSearch] = useState("");
  const [folders, setFolders] = useState<string[]>([]);
  const [directory, setDirectory] = useState<string | null>(null);
  const [prefix, setPrefix] = useState<string | null>(null);
  const nameInput = useRef<InputRef>(null);
  const [entryName, setEntryName] = useState("");
  const [pathError, setPathError] = useState(false);

  const [previousPath, setPreviousPath] = useState(activePath);
  if (activePath !== previousPath) {
    setPreviousPath(activePath);
    setDirectory(null);
    setPrefix(null);
  }
  const filesByPath = useMemo(
    () => new Map(files.map((file) => [file.path, file])),
    [files]
  );
  const tree = useMemo(
    () => buildSkillDetailTree(files, search, folders),
    [files, search, folders]
  );
  const addEntry = () => {
    if (disabled || prefix === null || !entryName.trim()) return;
    const path = prefix + entryName;
    const lower = path.toLowerCase();
    const isFile = Boolean(getFileExtension(path));
    if (
      !isValidSkillDraftPath(entryName) ||
      !isValidSkillDraftPath(path) ||
      path
        .split("/")
        .some((part) => part !== part.trim() || part.endsWith(".")) ||
      files.some(({ path: existing }) => {
        const key = existing.toLowerCase();
        return (
          key === lower ||
          key.startsWith(`${lower}/`) ||
          lower.startsWith(`${key}/`)
        );
      }) ||
      folders.some((folder) => {
        const key = folder.toLowerCase();
        return key === lower || key.startsWith(`${lower}/`);
      })
    ) {
      setPathError(true);
      return;
    }
    if (isFile) {
      onAdd({ path, content: "" });
      onSelect(path);
      setDirectory(null);
    } else {
      setFolders([...folders, path]);
      setDirectory(path);
    }
    setPrefix(null);
    setSearch("");
  };
  return (
    <>
      <aside className={panel.sidebar}>
        <div className={`${panel.toolbar} justify-between`}>
          <span>
            {t("skillRepository.detail.fileCount", { count: files.length })}
          </span>
          <Button
            type="link"
            size="small"
            disabled={disabled}
            icon={<Plus size={14} />}
            title={t("skillCreation.newFile")}
            aria-label={t("skillCreation.newFile")}
            onClick={() => {
              const parent =
                directory ?? activePath?.split("/").slice(0, -1).join("/");
              setPrefix(parent ? `${parent}/` : "");
              setEntryName("");
              setPathError(false);
            }}
          />
        </div>
        <div className="mx-2 mt-2">
          <Input
            allowClear
            prefix={<Search size={14} />}
            aria-label={t("skillManagement.detail.files")}
            value={search}
            onChange={(event) => setSearch(event.target.value)}
            placeholder={t("resourceCenter.search")}
          />
        </div>
        <div className="min-h-0 flex-1 overflow-auto p-2">
          <Tree
            className={`${panel.tree} ${panel.creationTree}`}
            key={`${search}:${files.length}:${folders.length}`}
            defaultExpandAll
            blockNode
            treeData={tree}
            selectedKeys={
              directory !== null ? [directory] : activePath ? [activePath] : []
            }
            onSelect={(_keys, info) => {
              setPrefix(null);
              if (!info.node.isLeaf) {
                setDirectory(info.selected ? String(info.node.key) : null);
              } else {
                setDirectory(null);
                onSelect(String(info.node.key));
              }
            }}
            titleRender={(node) => {
              const file = filesByPath.get(node.key);
              if (file && renderFileTitle)
                return renderFileTitle(file, node.title);
              return (
                <SkillFileTreeTitle name={node.title} isFile={node.isLeaf} />
              );
            }}
          />
        </div>
      </aside>
      {prefix !== null && (
        <Modal
          open
          centered
          width={440}
          afterOpenChange={(open) => {
            if (open) nameInput.current?.focus();
          }}
          title={t("skillCreation.newFile")}
          okText={t("common.confirm")}
          cancelText={t("common.cancel")}
          okButtonProps={{ disabled: disabled || !entryName.trim() }}
          onOk={addEntry}
          onCancel={() => setPrefix(null)}
        >
          <Input
            ref={nameInput}
            disabled={disabled}
            aria-label={t("skillCreation.filePath")}
            placeholder={t("skillCreation.filePath")}
            prefix={
              prefix ? (
                <span
                  title={prefix}
                  className="max-w-[min(40vw,176px)] truncate text-muted-foreground"
                >
                  {prefix}
                </span>
              ) : undefined
            }
            value={entryName}
            status={pathError ? "error" : undefined}
            onChange={(event) => {
              setEntryName(event.target.value);
              setPathError(false);
            }}
            onPressEnter={(event) => {
              if (event.nativeEvent.isComposing) return;
              event.preventDefault();
              event.stopPropagation();
              addEntry();
            }}
          />
          {pathError && (
            <p role="alert" className="mt-1 text-xs text-red-600">
              {t("skillCreation.invalidPath")}
            </p>
          )}
        </Modal>
      )}
    </>
  );
}
