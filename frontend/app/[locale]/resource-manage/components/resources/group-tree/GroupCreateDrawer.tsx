// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import React, { useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import {
  Button,
  ConfigProvider,
  Drawer,
  Form,
  Input,
  Steps,
  Table,
  Tag,
  Typography,
  message,
} from "antd";
import type { ColumnsType } from "antd/es/table";
import { UserIdentity } from "@/components/auth/UserIdentity";
import { UserIdentityLabel } from "@/components/auth/UserIdentityLabel";
import { useCasEnabled } from "@/hooks/auth/useCasEnabled";
import { useUserList } from "@/hooks/user/useUserList";
import GroupTreeSelect from "@/components/group/GroupTreeSelect";
import { groupNameRules, trimGroupName } from "@/hooks/group/groupNameRules";
import { getRoleColor } from "@/lib/auth";
import { localizedRoleLabel } from "@/lib/roles";
import {
  createGroup,
  type CreateGroupRequest,
  type Group,
} from "@/services/groupService";
import type { User } from "@/services/userService";
import { getTenantResourceLimitMessage } from "@/const/errorMessageI18n";

const BIND_USERS_PAGE_SIZE = 10;

/**
 * Control height for every input in this drawer.
 *
 * The brand theme pins Input to 28px while Select inherits the 32px global
 * control height, so the name field and the parent-group picker inside the
 * same form would render at different heights. Both are raised to one value
 * here, which also gives the 14px text enough vertical padding to stop looking
 * cramped.
 */
const DRAWER_CONTROL_HEIGHT = 36;

/** Theme override applying {@link DRAWER_CONTROL_HEIGHT} to all form controls. */
const DRAWER_THEME = {
  components: {
    Input: { controlHeight: DRAWER_CONTROL_HEIGHT },
    Select: { controlHeight: DRAWER_CONTROL_HEIGHT },
    Button: { controlHeight: DRAWER_CONTROL_HEIGHT },
  },
};

/**
 * Bottom gap under the step indicator, in px.
 *
 * This has to be an inline style rather than a Tailwind `mb-*` class: antd
 * spreads `resetComponent` (which sets `margin: 0`) onto the `.ant-steps` root
 * in `antd/lib/steps/style/index.js`, and cssinjs injects those rules without a
 * cascade layer while Tailwind v4 emits utilities inside `@layer utilities`.
 * Unlayered styles always win over layered ones, so `mb-6` is silently dropped
 * and the first form label ends up touching the step circles. An inline style
 * is not part of any layer and wins over both.
 */
const STEPS_GAP = 24;

/**
 * Width of the step-2 user search box, in px.
 *
 * Inline for the same cascade reason as {@link STEPS_GAP}:
 * `.ant-input-search { width: 100% }` is injected without a layer and beats any
 * Tailwind `w-*` class, which would otherwise stretch the box to the full
 * drawer width.
 */
const BIND_USERS_SEARCH_WIDTH = 320;

const { Text } = Typography;

interface GroupCreateDrawerProps {
  open: boolean;
  tenantId: string | null;
  /** Preselected parent for "new child group"; null opens a top-level create. */
  parentGroupId: number | null;
  groups: Group[];
  onClose: () => void;
  onCreated: (group: Group) => void;
}

/**
 * Two-step group creation drawer: step 1 name/description/parent, step 2
 * optional user binding with client-side search and pagination (selection is
 * preserved across pages). One POST /groups creates the group and binds the
 * selected users in a single backend transaction.
 */
export default function GroupCreateDrawer({
  open,
  tenantId,
  parentGroupId,
  groups,
  onClose,
  onCreated,
}: GroupCreateDrawerProps) {
  const { t } = useTranslation("common");
  const [form] = Form.useForm();
  const [step, setStep] = useState(0);
  const [selectedUserIds, setSelectedUserIds] = useState<string[]>([]);
  const [userSearch, setUserSearch] = useState("");
  const [userPage, setUserPage] = useState(1);
  const [submitting, setSubmitting] = useState(false);

  const { data: userData, isLoading: usersLoading } = useUserList(
    open ? tenantId : null
  );
  // The "Name" column shows a CAS name; without CAS sign-in there is none.
  const showCasName = useCasEnabled();
  const allUsers = useMemo(() => userData?.users ?? [], [userData]);

  const filteredUsers = useMemo(() => {
    const keyword = userSearch.trim().toLowerCase();
    if (!keyword) return allUsers;
    return allUsers.filter(
      (user) =>
        user.username?.toLowerCase().includes(keyword) ||
        user.cas_username?.toLowerCase().includes(keyword)
    );
  }, [allUsers, userSearch]);

  const goNext = async () => {
    try {
      await form.validateFields();
      setStep(1);
    } catch {
      // Validation errors are rendered by the form items.
    }
  };

  const handleCreate = async () => {
    if (!tenantId) {
      message.error(t("tenantResources.groups.noTenantSelected"));
      return;
    }
    setSubmitting(true);
    try {
      const values = await form.validateFields();
      const payload: CreateGroupRequest = {
        // The name is sent in the form the backend stores it.
        group_name: trimGroupName(values.name),
        group_description: values.description,
        parent_group_id: values.parent_group_id ?? null,
        user_ids: selectedUserIds,
      };
      const created = await createGroup(tenantId, payload);
      message.success(t("tenantResources.groups.created"));
      onCreated(created);
      onClose();
    } catch (error) {
      const errorMessage = error instanceof Error ? error.message : "";
      const limitMessage = getTenantResourceLimitMessage(error, t);
      const nameConflict = /Group name '(.*)' already exists/i.test(
        errorMessage
      );
      if (nameConflict) {
        message.error(t("tenantResources.groups.duplicateName"));
      } else if (limitMessage) {
        message.error(limitMessage);
      } else {
        message.error(errorMessage || t("common.unknownError"));
      }
    } finally {
      setSubmitting(false);
    }
  };

  const userColumns: ColumnsType<User> = useMemo(
    () => [
      {
        title: <UserIdentityLabel emailLabelKey="common.email" />,
        dataIndex: "username",
        key: "username",
        render: (value: string) => value || "-",
      },
      ...(showCasName
        ? [
            {
              title: t("tenantResources.groups.memberName"),
              dataIndex: "cas_username",
              key: "cas_username",
              width: "18%",
              render: (value: string | null | undefined) => (
                <UserIdentity casUsername={value} fallback="-" />
              ),
            } as ColumnsType<User>[number],
          ]
        : []),
      {
        title: t("tenantResources.users.role"),
        dataIndex: "role",
        key: "role",
        width: "24%",
        render: (role: string, record: User) => (
          <div className="flex flex-wrap gap-1">
            {(record.roles ?? [role]).map((value) => (
              <Tag key={value} color={getRoleColor(value)}>
                {localizedRoleLabel(value, record.role_names, t)}
              </Tag>
            ))}
          </div>
        ),
      },
    ],
    [t, showCasName]
  );

  return (
    <ConfigProvider theme={DRAWER_THEME}>
      <Drawer
        title={t("tenantResources.groups.createGroup")}
        open={open}
        onClose={onClose}
        size="min(760px, 100vw)"
        destroyOnHidden
        footer={
          <div className="flex justify-end gap-2">
            <Button onClick={onClose}>{t("common.cancel")}</Button>
            {step === 1 && (
              <Button onClick={() => setStep(0)}>
                {t("tenantResources.groups.prevStep")}
              </Button>
            )}
            {step === 0 ? (
              <Button type="primary" onClick={goNext}>
                {t("tenantResources.groups.nextStep")}
              </Button>
            ) : (
              <Button
                type="primary"
                loading={submitting}
                onClick={handleCreate}
              >
                {t("tenantResources.groups.createGroup")}
              </Button>
            )}
          </div>
        }
      >
        <Steps
          current={step}
          size="small"
          style={{ marginBottom: STEPS_GAP }}
          items={[
            { title: t("tenantResources.groups.createGroup") },
            { title: t("tenantResources.groups.stepBindUsers") },
          ]}
        />
        <div hidden={step !== 0}>
          <Form
            layout="vertical"
            form={form}
            initialValues={{ parent_group_id: parentGroupId }}
          >
            <Form.Item
              name="name"
              label={t("tenantResources.groups.name")}
              rules={groupNameRules(t)}
            >
              <Input placeholder={t("tenantResources.groups.enterName")} />
            </Form.Item>
            <Form.Item name="description" label={t("common.description")}>
              <Input.TextArea
                placeholder={t("tenantResources.groups.enterDescription")}
                rows={3}
              />
            </Form.Item>
            <Form.Item
              name="parent_group_id"
              label={t("tenantResources.groups.parentGroup")}
              extra={t("tenantResources.groups.parentHint")}
            >
              <GroupTreeSelect
                groups={groups}
                placeholder={t("tenantResources.groups.selectParent")}
              />
            </Form.Item>
          </Form>
        </div>
        <div hidden={step !== 1}>
          <div className="mb-1 font-medium">
            {t("tenantResources.groups.stepBindUsers")}
            <Text type="secondary" className="ml-1 text-xs">
              {t("tenantResources.groups.optionalSuffix")}
            </Text>
          </div>
          <Text type="secondary" className="mb-3 block text-xs">
            {t("tenantResources.groups.bindUsersHint")}
          </Text>
          <Input.Search
            allowClear
            style={{ width: BIND_USERS_SEARCH_WIDTH, marginBottom: 12 }}
            placeholder={t("tenantResources.groups.searchEmailOrName")}
            value={userSearch}
            onChange={(event) => {
              setUserPage(1);
              setUserSearch(event.target.value);
            }}
          />
          <Table
            rowKey="id"
            size="small"
            loading={usersLoading}
            dataSource={filteredUsers}
            columns={userColumns}
            rowSelection={{
              selectedRowKeys: selectedUserIds,
              onChange: (keys) => setSelectedUserIds(keys as string[]),
              preserveSelectedRowKeys: true,
            }}
            pagination={{
              current: userPage,
              pageSize: BIND_USERS_PAGE_SIZE,
              showSizeChanger: false,
              onChange: (page) => setUserPage(page),
            }}
          />
        </div>
      </Drawer>
    </ConfigProvider>
  );
}
