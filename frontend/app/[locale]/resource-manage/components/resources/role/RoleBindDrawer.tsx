// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { Button, Drawer } from "antd";
import { useTranslation } from "react-i18next";

import type { RoleSummary } from "@/services/roleService";

import UserPicker, {
  type RoleTagLabels,
  type UserPickerState,
} from "./UserPicker";
import styles from "./role.module.css";
import { displayRoleName } from "./roleUtils";

interface RoleBindDrawerProps {
  open: boolean;
  role: RoleSummary | null;
  tenantId: string;
  roleTags: RoleTagLabels;
  selectedUserIds: string[];
  binding: boolean;
  /** Search, page and group filter of the picker, owned by the list. */
  pickerState: UserPickerState;
  onPickerStateChange: (patch: Partial<UserPickerState>) => void;
  onSelectedChange: (ids: string[]) => void;
  onClose: () => void;
  onSubmit: () => void;
}

/** Drawer that adds tenant users to an existing custom role. */
export default function RoleBindDrawer({
  open,
  role,
  tenantId,
  roleTags,
  selectedUserIds,
  binding,
  pickerState,
  onPickerStateChange,
  onSelectedChange,
  onClose,
  onSubmit,
}: RoleBindDrawerProps) {
  const { t } = useTranslation();
  return (
    <Drawer
      open={open}
      onClose={onClose}
      title={
        role
          ? `${t("tenantResources.roles.bindUsers")} · ${displayRoleName(role, t)}`
          : t("tenantResources.roles.bindUsers")
      }
      width={880}
      destroyOnHidden
      footer={
        <div className={styles.footerActions}>
          <Button onClick={onClose}>{t("common.cancel")}</Button>
          <Button
            type="primary"
            loading={binding}
            disabled={selectedUserIds.length === 0}
            onClick={onSubmit}
          >
            {t("tenantResources.roles.bindSubmit")}
          </Button>
        </div>
      }
    >
      <div className={styles.root}>
        <UserPicker
          tenantId={tenantId}
          roleTags={roleTags}
          selectedUserIds={selectedUserIds}
          onSelectedChange={onSelectedChange}
          state={pickerState}
          onStateChange={onPickerStateChange}
          enabled={open}
        />
      </div>
    </Drawer>
  );
}
