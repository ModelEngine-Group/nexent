// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { Fragment, useId, useState } from "react";

import { Button, Drawer, Input, Tooltip } from "antd";
import { QuestionCircleOutlined } from "@ant-design/icons";
import { Check, X } from "lucide-react";
import { useTranslation } from "react-i18next";

import type {
  PermissionAction,
  PermissionPage,
  RoleDetail,
  RoleSummary,
} from "@/services/roleService";

import MenuPreview from "./MenuPreview";
import PermissionSelector from "./PermissionSelector";
import RoleDetailSummary from "./RoleDetailSummary";
import { RoleErrorState, RoleLoadingState } from "./RoleStateViews";
import UserPicker, {
  type RoleTagLabels,
  type UserPickerState,
} from "./UserPicker";
import styles from "./role.module.css";
import {
  ROLE_DESCRIPTION_MAX_LENGTH,
  ROLE_NAME_MAX_LENGTH,
  type RoleDraft,
  type RoleDrawerMode,
} from "./roleConstants";
import type { CatalogIndex } from "./roleUtils";
import { useMenuPreview, type PreviewContext } from "./useMenuPreview";

interface RoleDrawerProps {
  open: boolean;
  mode: RoleDrawerMode;
  /** 0 = role and permissions, 1 = bind users (create mode only). */
  createStep: number;
  detail: RoleDetail | null;
  detailLoading: boolean;
  draft: RoleDraft;
  catalog: PermissionPage[];
  actions: PermissionAction[];
  index: CatalogIndex;
  editable: boolean;
  saving: boolean;
  /** Points the last change added through a dependency. */
  autoAdded: Set<string>;
  catalogFailed: boolean;
  tenantId: string;
  roleTags: RoleTagLabels;
  selectedUserIds: string[];
  /** Search, page and group filter of the bind step, owned by the list. */
  pickerState: UserPickerState;
  onPickerStateChange: (patch: Partial<UserPickerState>) => void;
  previewContext: PreviewContext;
  onDraftChange: (draft: RoleDraft) => void;
  onTogglePermission: (code: string, checked: boolean) => void;
  onBulkPermissions: (codes: string[], checked: boolean) => void;
  onToggleMenu: (page: PermissionPage, checked: boolean) => void;
  onSetTabHidden: (id: string, hidden: boolean) => void;
  onRestoreTabs: (ids: string[]) => void;
  onSelectedUsersChange: (ids: string[]) => void;
  onCreateStepChange: (step: number) => void;
  onClose: () => void;
  onSave: () => void;
  onOpenMembers: (role: RoleSummary) => void;
}

/** Create, edit and read-only drawer of a role. */
export default function RoleDrawer({
  open,
  mode,
  createStep,
  detail,
  detailLoading,
  draft,
  catalog,
  actions,
  index,
  editable,
  saving,
  autoAdded,
  catalogFailed,
  tenantId,
  roleTags,
  selectedUserIds,
  pickerState,
  onPickerStateChange,
  previewContext,
  onDraftChange,
  onTogglePermission,
  onBulkPermissions,
  onToggleMenu,
  onSetTabHidden,
  onRestoreTabs,
  onSelectedUsersChange,
  onCreateStepChange,
  onClose,
  onSave,
  onOpenMembers,
}: RoleDrawerProps) {
  const { t } = useTranslation();
  const nameId = useId();
  const descriptionId = useId();
  const [activePageKey, setActivePageKey] = useState<string | null>(null);

  const detailView = mode === "view" || Boolean(detail?.is_builtin);
  const simplified = detail?.simplified === true;
  const preview = useMenuPreview(catalog, draft, detail, previewContext);
  const bindingStep = mode === "create" && createStep === 1;

  const title =
    mode === "create"
      ? t("tenantResources.roles.createTitle")
      : detailView
        ? t("tenantResources.roles.viewTitle")
        : t("tenantResources.roles.editTitle");

  const steps = [
    t("tenantResources.roles.createStep"),
    t("tenantResources.roles.bindStep"),
  ];

  const renderEditor = () => {
    if (detailLoading) return <RoleLoadingState rows={8} />;
    if (detailView) {
      return (
        <RoleDetailSummary
          detail={detail}
          draft={draft}
          catalog={catalog}
          actions={actions}
          index={index}
          onOpenMembers={onOpenMembers}
        />
      );
    }
    return (
      <>
        <div className={styles.field}>
          <label className={styles.fieldLabel} htmlFor={nameId}>
            <span className={styles.required}>*</span>
            {t("tenantResources.roles.name")}
          </label>
          <Input
            id={nameId}
            value={draft.name}
            disabled={!editable}
            onChange={(event) =>
              onDraftChange({ ...draft, name: event.target.value })
            }
            maxLength={ROLE_NAME_MAX_LENGTH}
            showCount
          />
        </div>
        <div className={styles.field}>
          <label className={styles.fieldLabel} htmlFor={descriptionId}>
            {t("tenantResources.roles.description")}
          </label>
          <Input.TextArea
            id={descriptionId}
            rows={3}
            value={draft.description}
            disabled={!editable}
            onChange={(event) =>
              onDraftChange({ ...draft, description: event.target.value })
            }
            maxLength={ROLE_DESCRIPTION_MAX_LENGTH}
            showCount
          />
        </div>
        {simplified ? (
          <div className={styles.infoBox}>
            {t("tenantResources.roles.memberCount")}: {detail?.user_count ?? 0}
          </div>
        ) : catalogFailed ? (
          <RoleErrorState title={t("tenantResources.roles.loadFailed")} />
        ) : (
          <>
            <div className={styles.sectionTitle}>
              {t("tenantResources.roles.menuAndPermission")}
              <Tooltip
                title={t("tenantResources.roles.permissionHelp")}
                trigger={["hover", "focus"]}
              >
                <button
                  type="button"
                  aria-label={t("tenantResources.roles.permissionHelpLabel")}
                  className={styles.helpButton}
                >
                  <QuestionCircleOutlined />
                </button>
              </Tooltip>
            </div>
            <PermissionSelector
              catalog={catalog}
              actions={actions}
              index={index}
              permissions={draft.permissions}
              editable={editable}
              autoAdded={autoAdded}
              activePageKey={activePageKey}
              onActivePageChange={setActivePageKey}
              onToggle={onTogglePermission}
              onBulk={onBulkPermissions}
            />
          </>
        )}
      </>
    );
  };

  return (
    <Drawer
      open={open}
      onClose={onClose}
      title={
        <div className={styles.drawerHeader}>
          <span className={styles.drawerTitle}>{title}</span>
          <button
            type="button"
            aria-label={t("common.close")}
            className={styles.iconButton}
            onClick={onClose}
          >
            <X size={18} aria-hidden="true" />
          </button>
        </div>
      }
      width={1120}
      closable={false}
      styles={{
        header: { padding: "18px 24px" },
        body: {
          padding: 0,
          display: "flex",
          flexDirection: "column",
          overflow: "hidden",
        },
        footer: { padding: "12px 24px" },
      }}
      footer={
        <div className={styles.footerActions}>
          <Button onClick={onClose}>
            {detailView ? t("common.close") : t("common.cancel")}
          </Button>
          {mode === "create" ? (
            <>
              {createStep === 1 && (
                <Button onClick={() => onCreateStepChange(0)}>
                  {t("common.previous")}
                </Button>
              )}
              <Button type="primary" loading={saving} onClick={onSave}>
                {t("tenantResources.roles.createSubmit")}
              </Button>
              {createStep === 0 && (
                <Button onClick={() => onCreateStepChange(1)}>
                  {t("common.next")}
                </Button>
              )}
            </>
          ) : editable ? (
            <Button type="primary" loading={saving} onClick={onSave}>
              {t("common.save")}
            </Button>
          ) : null}
        </div>
      }
      destroyOnHidden
    >
      {mode === "create" && (
        <nav className={styles.stepper} aria-label={title}>
          {steps.map((label, stepIndex) => (
            <Fragment key={label}>
              {stepIndex > 0 && (
                <span className={styles.stepLine} aria-hidden="true" />
              )}
              <button
                type="button"
                className={`${styles.step} ${
                  createStep === stepIndex
                    ? styles.stepActive
                    : createStep > stepIndex
                      ? styles.stepDone
                      : ""
                }`}
                aria-current={createStep === stepIndex ? "step" : undefined}
                onClick={() => onCreateStepChange(stepIndex)}
              >
                <span className={styles.stepIndex}>
                  {createStep > stepIndex ? (
                    <Check size={12} aria-hidden="true" />
                  ) : (
                    stepIndex + 1
                  )}
                </span>
                {label}
              </button>
            </Fragment>
          ))}
        </nav>
      )}
      {bindingStep ? (
        <div className={styles.bindStep}>
          <div className={styles.sectionTitle}>
            {t("tenantResources.roles.bindUsers")}{" "}
            <span className={styles.cellSecondary}>
              {t("tenantResources.roles.optional")}
            </span>
          </div>
          <div className={styles.sectionHint}>
            {t("tenantResources.roles.bindHint")}
          </div>
          <UserPicker
            tenantId={tenantId}
            roleTags={roleTags}
            selectedUserIds={selectedUserIds}
            onSelectedChange={onSelectedUsersChange}
            state={pickerState}
            onStateChange={onPickerStateChange}
            enabled={open}
          />
        </div>
      ) : (
        <div className={styles.editorBody}>
          <div className={styles.editorMain}>{renderEditor()}</div>
          {!simplified && !detailLoading && !catalogFailed && (
            <MenuPreview
              menus={preview.menus}
              hiddenMenus={preview.hiddenMenus}
              editable={editable}
              activePageKey={activePageKey}
              onToggleMenu={onToggleMenu}
              onSetTabHidden={onSetTabHidden}
              onRestoreTabs={onRestoreTabs}
            />
          )}
        </div>
      )}
    </Drawer>
  );
}
