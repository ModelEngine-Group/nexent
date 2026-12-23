// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import { useState } from "react";
import { Button, Modal, Radio } from "antd";
import { useTranslation } from "react-i18next";
import type { Group } from "@/services/groupService";
import type {
  GrantConfig,
  GrantDraft,
  GrantResourceType,
  GrantScope,
} from "@/types/resourceGrant";
import GrantGroupTable from "./GrantGroupTable";

interface ResourceGrantDialogProps {
  resourceName?: string;
  resourceType?: GrantResourceType;
  coverageTenantId?: string;
  saving?: boolean;
  config: GrantConfig;
  groups: Group[];
  initial: GrantDraft;
  readOnly: boolean;
  onCancel: () => void;
  onConfirm: (draft: GrantDraft) => void;
}

const PRIVATE_HELP = {
  kb: "resourceGrant.knowledgeHelp",
  agent: "resourceGrant.agentHelp",
  mcp: "resourceGrant.mcpHelp",
  skill: "resourceGrant.skillHelp",
  model: "resourceGrant.modelEmptyHelp",
  aidp_kb: "resourceGrant.aidpKnowledgeHelp",
};

export function ResourceGrantDialog({
  resourceName,
  saving,
  config,
  resourceType = config.resource_type ?? "kb",
  coverageTenantId,
  groups,
  initial,
  readOnly,
  onCancel,
  onConfirm,
}: ResourceGrantDialogProps) {
  const { t } = useTranslation("common");
  const hasAll = config.scopes.some((item) => item.code === "all");
  const hasPrivate = config.default_action === "view" && hasAll;
  const [scope, setScope] = useState<GrantScope | "private">(
    hasPrivate && initial.scope === "groups" && !initial.items.length
      ? "private"
      : initial.scope
  );
  const [items, setItems] = useState(initial.items);
  // Legacy public grants can be narrowed but cannot be restored once removed.
  const legacyAll = initial.scope === "all" && !hasAll && scope === "all";
  const options = [
    ...(hasPrivate
      ? [{ value: "private", label: t("knowledgeBase.create.access.PRIVATE") }]
      : []),
    ...(legacyAll
      ? [{ value: "all", label: t("resourceGrant.tenantPublic") }]
      : []),
    ...config.scopes.map(({ code }) => ({
      value: code,
      label: t(
        code === "groups"
          ? "resourceGrant.specificGroups"
          : "resourceGrant.tenantPublic"
      ),
    })),
  ];
  const scopePicker =
    options.length > 1 ? (
      <Radio.Group
        aria-label={t("resourceGrant.scope")}
        className="!flex flex-wrap gap-2"
        options={options}
        disabled={readOnly || saving}
        value={scope}
        onChange={(event) => setScope(event.target.value)}
      />
    ) : null;
  // The tenant-wide checkmarks are a preview. Never copy them into the group draft.
  const draft: GrantDraft = {
    scope: scope === "private" ? "groups" : scope,
    items: scope === "groups" ? items : [],
    ...(scope === "all" && initial.scope === "all" && initial.action
      ? { action: initial.action }
      : {}),
  };

  return (
    <Modal
      open
      centered
      width="min(720px, calc(100vw - 24px))"
      title={
        <div className="pr-6 [overflow-wrap:anywhere]">
          {t(readOnly ? "resourceGrant.view" : "resourceGrant.edit")}
          {resourceName && ` · ${resourceName}`}
        </div>
      }
      styles={{
        body: { maxHeight: "calc(100dvh - 190px)", overflowY: "auto" },
      }}
      okButtonProps={{
        disabled: hasPrivate && scope === "groups" && !items.length,
      }}
      confirmLoading={saving}
      cancelButtonProps={{ disabled: saving }}
      onCancel={saving ? undefined : onCancel}
      onOk={() => {
        if (!readOnly && !saving) onConfirm(draft);
      }}
      okText={t(resourceName ? "common.save" : "common.confirm")}
      cancelText={t("common.cancel")}
      footer={
        readOnly ? (
          <Button onClick={onCancel}>{t("common.close")}</Button>
        ) : undefined
      }
    >
      <p className="mb-4 text-body-1 text-[var(--color-text-secondary)]">
        {t(
          readOnly
            ? "resourceGrant.viewDescription"
            : "resourceGrant.editDescription",
          { resource: t(`resourceGrant.types.${resourceType}`) }
        )}
      </p>
      {scope === "private" ? (
        <div className="flex flex-col gap-4">
          {scopePicker}
          <p className="text-body-1 text-[var(--color-text-secondary)]">
            {t(PRIVATE_HELP[resourceType])}
          </p>
        </div>
      ) : (
        <GrantGroupTable
          key={scope}
          resourceType={resourceType}
          config={config}
          groupList={groups}
          saved={initial}
          draft={draft}
          disabled={!!saving}
          readOnly={readOnly}
          dialog
          scopePicker={scopePicker}
          coverageTenantId={coverageTenantId}
          onChange={setItems}
        />
      )}
    </Modal>
  );
}
