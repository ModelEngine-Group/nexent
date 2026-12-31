// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"use client";

import { isTenantAdmin, roleLabelKey } from "@/lib/roles";
import { withBasePath } from "@/lib/basePath";

import React, { useState, useEffect } from "react";
import {
  Button,
  Typography,
  Space,
  Modal,
  Form,
  Input,
  App,
  Flex,
  Alert,
  Tag,
  Tooltip,
} from "antd";
import { motion } from "framer-motion";
import { useTranslation } from "react-i18next";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  User,
  LogOut,
  Trash2,
  Shield,
  Mail,
  Edit,
  ChevronRight,
  KeySquare,
  KeyRound,
  Copy,
} from "lucide-react";
import { useAuthorizationContext } from "@/components/providers/AuthorizationProvider";
import { useAuthenticationContext } from "@/components/providers/AuthenticationProvider";
import { useGroupList } from "@/hooks/group/useGroupList";
import { useMemo } from "react";
import { DeleteAccountModal } from "@/components/auth/DeleteAccountModal";
import { OAuthAccountsSection } from "@/components/settings/OAuthAccountsSection";
import log from "@/lib/logger";
import { authService } from "@/services/authService";
import { oauthService } from "@/services/oauthService";
import { getStrengthLevel } from "@/lib/utils";
import { isValidUsername } from "@/lib/userIdentity";
import { copyToClipboard } from "@/lib/clipboard";
import { useConfirmModal } from "@/hooks/useConfirmModal";
import {
  getUserTokens,
  deleteUserToken,
  createUserToken,
} from "@/services/tokenService";
import { ErrorCode } from "@/const/errorCode";

/**
 * UserProfileComp - User profile and account settings component
 *
 * Features:
 * - Display user profile information (email, role, etc.)
 * - Edit user profile
 * - Change password
 * - Logout
 * - Delete account (with confirmation)
 */
export default function UserProfileComp() {
  const { t } = useTranslation("common");
  const { message: antdMessage } = App.useApp();
  const { logout, revoke, isLoading } = useAuthenticationContext();
  const {
    user,
    groupIds,
    refetch: refetchAuthorization,
  } = useAuthorizationContext();
  const queryClient = useQueryClient();
  const { confirm } = useConfirmModal();
  const { data: oauthConfig } = useQuery({
    queryKey: ["oauth", "config"],
    queryFn: () => oauthService.getConfig(),
    enabled: !!user,
  });
  const isOAuthLoginEnabled =
    oauthConfig?.enabled &&
    (oauthConfig.login_mode === "button" || oauthConfig.login_mode === "force");

  // Fetch groups for group name mapping
  const { data: groupData } = useGroupList(user?.tenantId || null);
  const groups = groupData?.groups || [];

  // Create group name mapping from group_id to group_name
  const groupNameMap = useMemo(() => {
    const map = new Map<number, string>();
    groups.forEach((group) => {
      map.set(group.group_id, group.group_name);
    });
    return map;
  }, [groups]);

  // Get user's group names
  const userGroupNames = useMemo(() => {
    if (!groupIds || groupIds.length === 0) return [];
    return groupIds.map((id) => ({
      id,
      name: groupNameMap.get(id) || t("common.unknown"),
      description:
        groups.find((g) => g.group_id === id)?.group_description || "",
    }));
  }, [groupIds, groupNameMap, groups, t]);

  // Modal states
  const [isEditModalOpen, setIsEditModalOpen] = useState(false);
  const [editSaving, setEditSaving] = useState(false);
  const [isPasswordModalOpen, setIsPasswordModalOpen] = useState(false);
  const [isDeleteModalOpen, setIsDeleteModalOpen] = useState(false);

  const [passwordSaving, setPasswordSaving] = useState(false);
  const [passwordError, setPasswordError] = useState("");

  // AK/SK state
  // akInfo is what the user sees (always masked) and akCopyValue is the secret
  // written to the clipboard, so display and copy never diverge.
  const [akInfo, setAkInfo] = useState<string | null>(null);
  const [akCopyValue, setAkCopyValue] = useState<string | null>(null);
  const [canCopyAk, setCanCopyAk] = useState(false);
  const [existingTokenIds, setExistingTokenIds] = useState<number[]>([]);
  const [isLoadingAkSk, setIsLoadingAkSk] = useState(false);
  const [isGeneratingAkSk, setIsGeneratingAkSk] = useState(false);

  // Form instances
  const [editForm] = Form.useForm<{ username: string }>();
  const [passwordForm] = Form.useForm();
  const newPasswordValue = Form.useWatch<string>("newPassword", passwordForm);
  const passwordStrength = newPasswordValue
    ? getStrengthLevel(newPasswordValue, t)
    : null;

  // Check if user is admin or super admin (cannot delete account)
  const isAdminOrSuperAdmin = isTenantAdmin(user);
  const isCasUser = user?.authProvider === "cas";
  const email = user?.email?.trim();
  const username = user?.username?.trim() || (isCasUser ? email : undefined);
  const getRoleDisplayName = (role: string) => {
    const builtinKey = roleLabelKey(role);
    if (builtinKey) return t(builtinKey);
    return user?.roleNames?.[role] ?? role;
  };

  // Handle logout
  const handleLogout = () => {
    confirm({
      title: t("auth.confirmLogout"),
      content: t("auth.confirmLogoutPrompt"),
      onOk: () => {
        logout();
      },
    });
  };

  // Handle delete account
  const handleDeleteAccount = async () => {
    if (isAdminOrSuperAdmin || isCasUser) return;

    try {
      await revoke();
      // revoke() only resolves after the backend confirmed the deletion and
      // the success message was shown; navigate away just in that case.
      window.location.href = withBasePath("/");
    } catch (error) {
      log.error("Delete account failed:", error);
      antdMessage.error(t("auth.revokeFailed"));
    }
  };

  // Fetch AK/SK info on mount
  useEffect(() => {
    const fetchAkSkInfo = async () => {
      if (!user?.id) return;
      setIsLoadingAkSk(true);
      try {
        const tokens = await getUserTokens(user.id);
        if (tokens.length > 0) {
          setAkInfo(tokens[0].masked_access_key ?? tokens[0].access_key);
          setAkCopyValue(tokens[0].can_copy ? tokens[0].access_key : null);
          setCanCopyAk(tokens[0].can_copy);
          setExistingTokenIds(tokens.map((t) => t.token_id));
        } else {
          setAkInfo(null);
          setAkCopyValue(null);
          setCanCopyAk(false);
          setExistingTokenIds([]);
        }
      } catch (error) {
        log.error("Failed to fetch AK/SK info:", error);
      } finally {
        setIsLoadingAkSk(false);
      }
    };

    fetchAkSkInfo();
  }, [user?.id]);

  // Handle generate AK/SK: delete existing tokens first, then create a new one
  const handleGenerateAkSk = async () => {
    setIsGeneratingAkSk(true);
    try {
      for (const tokenId of existingTokenIds) {
        await deleteUserToken(tokenId);
      }

      const newToken = await createUserToken();
      setAkInfo(newToken.masked_access_key ?? newToken.access_key);
      setAkCopyValue(newToken.access_key);
      setCanCopyAk(true);
      setExistingTokenIds([newToken.token_id]);
      antdMessage.success(
        t("profile.generateAkSkSuccess") || "Access key generated successfully"
      );
    } catch (error) {
      antdMessage.error(
        t("profile.generateAkSkFailed") || "Failed to generate access key"
      );
    } finally {
      setIsGeneratingAkSk(false);
    }
  };

  // Handle copy AK to clipboard
  const handleCopyAk = async () => {
    const valueToCopy = akCopyValue ?? akInfo;
    if (valueToCopy) {
      try {
        await copyToClipboard(valueToCopy);
        antdMessage.success(
          t("profile.copyAkSuccess") || "Access key copied to clipboard"
        );
      } catch (error) {
        antdMessage.error(
          t("profile.copyAkFailed") || "Failed to copy access key"
        );
      }
    }
  };

  const openEditModal = () => {
    editForm.setFields([
      { name: "username", value: user?.username ?? "", errors: [] },
    ]);
    setIsEditModalOpen(true);
  };

  const saveUsername = async ({
    username: nextUsername,
  }: {
    username: string;
  }) => {
    setEditSaving(true);
    try {
      await authService.updateUsername(nextUsername.trim());
      await refetchAuthorization();
      void queryClient.invalidateQueries({ queryKey: ["users"] });
      antdMessage.success(t("profile.updateSuccess"));
      setIsEditModalOpen(false);
    } catch (error) {
      const detail = error instanceof Error ? error.message : "";
      const key =
        detail === "USERNAME_ALREADY_EXISTS"
          ? "auth.usernameTaken"
          : detail === "USERNAME_INVALID"
            ? "auth.usernameInvalid"
            : "profile.updateUsernameFailed";
      editForm.setFields([{ name: "username", errors: [t(key)] }]);
    } finally {
      setEditSaving(false);
    }
  };

  return (
    <Flex vertical className="h-full w-full">
      {/* Page header */}
      <div className="flex-shrink-0 w-full px-4 md:px-8 lg:px-16 py-8">
        <div className="max-w-2xl mx-auto">
          <motion.div
            initial={{ opacity: 0, y: -8 }}
            animate={{ opacity: 1, y: 0 }}
            transition={{ duration: 0.35 }}
          >
            <div className="flex items-center gap-3">
              <div className="w-12 h-12 rounded-full bg-gradient-to-br from-blue-500 to-indigo-500 flex items-center justify-center shadow-sm">
                <User className="h-6 w-6 text-white" />
              </div>
              <div>
                <h1 className="text-2xl font-bold text-gray-900 dark:text-gray-100">
                  {t("profile.title") || "User Profile"}
                </h1>
                <p className="text-slate-500 dark:text-slate-400 text-sm mt-0.5">
                  {t("profile.subtitle") || "Manage your account settings"}
                </p>
              </div>
            </div>
          </motion.div>
        </div>
      </div>

      {/* Main content area */}
      <div className="flex-1 overflow-auto px-4 md:px-8 lg:px-16 py-2">
        <div className="max-w-2xl mx-auto space-y-4">
          {/* Account Info Section */}
          <motion.div
            initial={{ opacity: 0, y: 8 }}
            animate={{ opacity: 1, y: 0 }}
            transition={{ duration: 0.35, delay: 0.1 }}
          >
            <div className="bg-white dark:bg-gray-800 rounded-xl shadow-sm border border-gray-100 dark:border-gray-700 overflow-hidden">
              {/* Header */}
              <div className="px-6 py-4 border-b border-gray-100 dark:border-gray-700 flex items-center justify-between">
                <div className="flex items-center gap-2">
                  <Mail className="h-5 w-5 text-blue-500" />
                  <span className="font-medium text-gray-900 dark:text-gray-100">
                    {t("profile.profileInfo") || "Account Info"}
                  </span>
                </div>
                <Button
                  type="text"
                  size="small"
                  icon={<Edit className="h-4 w-4" />}
                  disabled={!user}
                  onClick={openEditModal}
                >
                  {t("common.edit") || "Edit"}
                </Button>
              </div>

              {/* Info Items */}
              <div className="divide-y divide-gray-50 dark:divide-gray-700/50">
                <div className="flex items-start justify-between gap-4 px-6 py-3">
                  <span className="shrink-0 text-gray-500 dark:text-gray-400 text-sm">
                    {t("profile.username")}
                  </span>
                  <span className="min-w-0 text-right text-gray-900 dark:text-gray-100 text-sm font-medium [overflow-wrap:anywhere]">
                    {username || "-"}
                  </span>
                </div>
                {!isCasUser && (
                  <div className="flex items-start justify-between gap-4 px-6 py-3">
                    <span className="shrink-0 text-gray-500 dark:text-gray-400 text-sm">
                      {t("common.email")}
                    </span>
                    <span className="min-w-0 text-right text-gray-900 dark:text-gray-100 text-sm font-medium [overflow-wrap:anywhere]">
                      {email || "-"}
                    </span>
                  </div>
                )}
                <div className="px-6 py-3 flex items-center justify-between">
                  <span className="text-gray-500 dark:text-gray-400 text-sm">
                    {t("profile.role") || "Role"}
                  </span>
                  <span className="flex max-w-[60%] flex-wrap justify-end gap-1 text-sm font-medium">
                    {[...(user?.roles ?? [user?.role || "USER"])]
                      .filter(Boolean)
                      .sort(
                        (a, b) =>
                          Number(Boolean(roleLabelKey(b))) -
                          Number(Boolean(roleLabelKey(a)))
                      )
                      .map((role) => (
                        <Tag
                          key={role}
                          color={roleLabelKey(role) ? undefined : "blue"}
                          bordered={Boolean(roleLabelKey(role))}
                        >
                          {getRoleDisplayName(role)}
                        </Tag>
                      ))}
                  </span>
                </div>
                <div className="px-6 py-3 flex items-center justify-between">
                  <span className="text-gray-500 dark:text-gray-400 text-sm">
                    {t("agent.userGroup") || "User Group"}
                  </span>
                  <div className="flex flex-wrap gap-1 justify-end max-w-[50%]">
                    {userGroupNames.length > 0 ? (
                      userGroupNames.map((group) => (
                        <Tooltip
                          key={group.id}
                          title={
                            group.description ||
                            t("tenantResources.groups.noDescription")
                          }
                        >
                          <Tag
                            color="blue"
                            className="cursor-pointer hover:opacity-80 transition-opacity"
                          >
                            <span className="font-medium">{group.name}</span>
                          </Tag>
                        </Tooltip>
                      ))
                    ) : (
                      <span className="text-gray-400 text-sm">
                        {t("agent.userGroup.empty")}
                      </span>
                    )}
                  </div>
                </div>
              </div>
            </div>
          </motion.div>

          {/* Security Section */}
          <motion.div
            initial={{ opacity: 0, y: 8 }}
            animate={{ opacity: 1, y: 0 }}
            transition={{ duration: 0.35, delay: 0.15 }}
          >
            <div className="bg-white dark:bg-gray-800 rounded-xl shadow-sm border border-gray-100 dark:border-gray-700 overflow-hidden">
              <div className="px-6 py-4 border-b border-gray-100 dark:border-gray-700 flex items-center gap-2">
                <Shield className="h-5 w-5 text-green-500" />
                <span className="font-medium text-gray-900 dark:text-gray-100">
                  {t("profile.securitySettings") || "Security"}
                </span>
              </div>

              <div className="divide-y divide-gray-50 dark:divide-gray-700/50">
                <button
                  type="button"
                  className="w-full px-6 py-3 flex items-center justify-between text-left hover:bg-gray-50 dark:hover:bg-gray-700/50 transition-colors disabled:opacity-50"
                  disabled={!user}
                  onClick={openEditModal}
                >
                  <div className="flex items-center gap-3">
                    <div className="w-8 h-8 rounded-lg bg-blue-50 dark:bg-blue-900/20 flex items-center justify-center">
                      <Edit className="h-4 w-4 text-blue-500" />
                    </div>
                    <div>
                      <div className="text-sm font-medium text-gray-900 dark:text-gray-100">
                        {t("profile.editProfile") || "Edit Profile"}
                      </div>
                      <div className="text-xs text-gray-500 dark:text-gray-400">
                        {t("profile.editProfileDesc") ||
                          "Update your account information"}
                      </div>
                    </div>
                  </div>
                  <ChevronRight className="h-4 w-4 text-gray-400" />
                </button>

                <div
                  className="w-full px-6 py-3 flex items-center justify-between hover:bg-gray-50 dark:hover:bg-gray-700/50 transition-colors cursor-pointer"
                  onClick={() => setIsPasswordModalOpen(true)}
                >
                  <div className="flex items-center gap-3">
                    <div className="w-8 h-8 rounded-lg bg-green-50 dark:bg-green-900/20 flex items-center justify-center">
                      <KeyRound className="h-4 w-4 text-green-500" />
                    </div>
                    <div>
                      <div className="text-sm font-medium text-gray-900 dark:text-gray-100">
                        {t("profile.changePassword") || "Change Password"}
                      </div>
                      <div className="text-xs text-gray-500 dark:text-gray-400">
                        {t("profile.passwordDesc") || "Update your password"}
                      </div>
                    </div>
                  </div>
                  <ChevronRight className="h-4 w-4 text-gray-400" />
                </div>

                {/* Generate Access Token Option */}
                <div
                  className="w-full px-6 py-3 flex items-center justify-between hover:bg-gray-50 dark:hover:bg-gray-700/50 transition-colors cursor-pointer"
                  onClick={() => {
                    if (akInfo) {
                      Modal.confirm({
                        title:
                          t("profile.generateAkSkConfirmTitle") ||
                          "Generate New Access Key",
                        content:
                          t("profile.generateAkSkConfirmContent") ||
                          "You already have an access key. Generating a new one will overwrite the existing key. Continue?",
                        okText: t("common.confirm") || "Confirm",
                        cancelText: t("common.cancel") || "Cancel",
                        onOk: handleGenerateAkSk,
                        okButtonProps: { loading: isGeneratingAkSk },
                      });
                    } else {
                      handleGenerateAkSk();
                    }
                  }}
                >
                  <div className="flex items-center gap-3">
                    <div className="w-8 h-8 rounded-lg bg-purple-50 dark:bg-purple-900/20 flex items-center justify-center">
                      <KeySquare className="h-4 w-4 text-purple-500" />
                    </div>
                    <div>
                      <div className="text-sm font-medium text-gray-900 dark:text-gray-100">
                        {t("profile.generateAkSk") || "Generate Access Token"}
                      </div>
                      {akInfo ? (
                        <div className="flex items-center gap-1">
                          <span className="text-xs font-mono text-purple-600 dark:text-purple-400">
                            {akInfo}
                          </span>
                          {canCopyAk && (
                            <Button
                              type="text"
                              size="small"
                              icon={<Copy className="h-3 w-3" />}
                              onClick={(e) => {
                                e.stopPropagation();
                                handleCopyAk();
                              }}
                              className="text-gray-400 hover:text-purple-500 p-0 h-auto"
                            />
                          )}
                          <Button
                            type="text"
                            size="small"
                            icon={<Trash2 className="h-3 w-3" />}
                            onClick={(e) => {
                              e.stopPropagation();
                              Modal.confirm({
                                title:
                                  t("profile.deleteAkSkConfirmTitle") ||
                                  "Delete Access Key",
                                content:
                                  t("profile.deleteAkSkConfirmContent") ||
                                  "Are you sure you want to delete this access key? This action cannot be undone.",
                                okText: t("common.confirm") || "Confirm",
                                cancelText: t("common.cancel") || "Cancel",
                                okButtonProps: { danger: true },
                                onOk: async () => {
                                  try {
                                    for (const tokenId of existingTokenIds) {
                                      await deleteUserToken(tokenId);
                                    }
                                    setAkInfo(null);
                                    setCanCopyAk(false);
                                    setExistingTokenIds([]);
                                    antdMessage.success(
                                      t("profile.deleteAkSkSuccess") ||
                                        "Access key deleted successfully"
                                    );
                                  } catch (error) {
                                    antdMessage.error(
                                      t("profile.deleteAkSkFailed") ||
                                        "Failed to delete access key"
                                    );
                                  }
                                },
                              });
                            }}
                            className="text-gray-400 hover:text-red-500 p-0 h-auto"
                          />
                        </div>
                      ) : (
                        <div className="text-xs text-gray-500 dark:text-gray-400">
                          {t("profile.generateAkSkDesc") ||
                            "Create or regenerate your API access key"}
                        </div>
                      )}
                    </div>
                  </div>
                  <ChevronRight className="h-4 w-4 text-gray-400" />
                </div>

                <button
                  disabled={isCasUser}
                  onClick={() => {
                    if (isCasUser) return;
                    setIsDeleteModalOpen(true);
                  }}
                  className={`w-full px-6 py-3 flex items-center justify-between transition-colors text-left ${
                    isCasUser
                      ? "cursor-not-allowed opacity-50"
                      : "hover:bg-red-50 dark:hover:bg-red-900/20"
                  }`}
                >
                  <div className="flex items-center gap-3">
                    <div className="w-8 h-8 rounded-lg bg-red-50 dark:bg-red-900/20 flex items-center justify-center">
                      <Trash2 className="h-4 w-4 text-red-500" />
                    </div>
                    <div>
                      <div className="text-sm font-medium text-red-600 dark:text-red-400">
                        {t("profile.deleteAccount") || "Delete Account"}
                      </div>
                      <div className="text-xs text-red-400 dark:text-red-500">
                        {t("profile.deleteAccountDesc") ||
                          "Permanently delete your account"}
                      </div>
                    </div>
                  </div>
                  <ChevronRight className="h-4 w-4 text-red-400" />
                </button>

                {/* Logout Button - Centered at bottom of Security Section */}
                <div className="px-6 py-3 flex justify-center border-t border-gray-50 dark:border-gray-700/50 mt-2">
                  <Button
                    type="text"
                    danger
                    size="large"
                    icon={<LogOut className="h-4 w-4" />}
                    onClick={handleLogout}
                    loading={isLoading}
                    className="text-gray-500 hover:text-red-500"
                  >
                    <span className="text-sm font-medium">
                      {t("auth.logout") || "Logout"}
                    </span>
                  </Button>
                </div>
              </div>
            </div>
          </motion.div>
        </div>
      </div>

      {/* Edit Profile Modal */}
      <Modal
        title={
          <Space>
            <Edit className="h-5 w-5 text-blue-500" />
            <span>{t("profile.editProfile") || "Edit Profile"}</span>
          </Space>
        }
        open={isEditModalOpen}
        onOk={() => editForm.submit()}
        onCancel={() => setIsEditModalOpen(false)}
        confirmLoading={editSaving}
        cancelButtonProps={{ disabled: editSaving }}
        closable={!editSaving}
        keyboard={!editSaving}
        mask={{ closable: !editSaving }}
        okText={t("common.save") || "Save"}
        cancelText={t("common.cancel") || "Cancel"}
      >
        <Form
          name="profileUsername"
          form={editForm}
          layout="vertical"
          onFinish={saveUsername}
          disabled={editSaving}
        >
          <Form.Item
            name="username"
            label={t("profile.username")}
            rules={[
              {
                required: true,
                whitespace: true,
                message: t("auth.usernameRequired"),
              },
              {
                validator: (_, value: string | undefined) =>
                  !value || isValidUsername(value)
                    ? Promise.resolve()
                    : Promise.reject(new Error(t("auth.usernameInvalid"))),
              },
            ]}
          >
            <Input
              autoComplete="username"
              placeholder={t("auth.usernamePlaceholder")}
            />
          </Form.Item>
        </Form>
      </Modal>

      {/* Change Password Modal */}
      <Modal
        title={
          <span className="flex items-center gap-2.5 text-lg font-semibold">
            <KeyRound
              size={18}
              className="text-[var(--color-text-secondary)]"
              aria-hidden
            />
            {t("profile.changePassword")}
          </span>
        }
        open={isPasswordModalOpen}
        onOk={() => passwordForm.submit()}
        onCancel={() => {
          setIsPasswordModalOpen(false);
          passwordForm.resetFields();
          setPasswordError("");
        }}
        okText={t("common.save")}
        cancelText={t("common.cancel")}
        centered
        width={460}
        confirmLoading={passwordSaving}
        closable={!passwordSaving}
        keyboard={!passwordSaving}
        mask={{ closable: !passwordSaving }}
        cancelButtonProps={{ disabled: passwordSaving }}
        classNames={{
          header:
            "!mb-5 !border-b !border-[var(--color-border-separator)] !pb-4",
          footer: "!mt-5 !pt-4",
        }}
      >
        {passwordError && (
          <Alert className="mb-4" type="error" showIcon title={passwordError} />
        )}
        <Form
          form={passwordForm}
          layout="vertical"
          size="large"
          disabled={passwordSaving}
          className="[&_.ant-form-item-label]:!pb-1"
          onFinish={async (values) => {
            if (passwordSaving) return;
            setPasswordSaving(true);
            setPasswordError("");
            try {
              const result = await authService.updatePassword(
                values.currentPassword,
                values.newPassword
              );
              if (result.error || result.errorCode) {
                const errorMessages: Record<string, string> = {
                  [ErrorCode.INVALID_CREDENTIALS]: "profile.invalidOldPassword",
                  [ErrorCode.PASSWORD_WEAK]: "profile.passwordWeak",
                  [ErrorCode.PASSWORD_SAME_AS_OLD]: "profile.passwordSameAsOld",
                };
                setPasswordError(
                  t(
                    errorMessages[result.errorCode ?? ""] ??
                      "profile.updatePasswordFailed"
                  )
                );
                return;
              }
              antdMessage.success(t("profile.passwordUpdateSuccess"));
              setIsPasswordModalOpen(false);
              passwordForm.resetFields();
            } finally {
              setPasswordSaving(false);
            }
          }}
        >
          <Form.Item
            name="currentPassword"
            label={t("profile.currentPassword") || "Current Password"}
            rules={[{ required: true, message: t("auth.passwordRequired") }]}
          >
            <Input.Password autoComplete="current-password" />
          </Form.Item>
          <Form.Item
            name="newPassword"
            label={t("profile.newPassword") || "New Password"}
            rules={[
              { required: true, message: t("auth.passwordRequired") },
              {
                pattern: /^(?=.*[a-z])(?=.*[A-Z])(?=.*\d).{8,}$/,
                message:
                  t("auth.passwordStrengthError") ||
                  "Password must contain uppercase, lowercase, and digit",
              },
            ]}
          >
            <Input.Password autoComplete="new-password" />
          </Form.Item>

          {/* Password Strength Indicator */}
          {passwordStrength && (
            <div className="mb-5 -mt-3">
              <div className="mb-2 flex justify-between gap-2 text-xs">
                <Typography.Text type="secondary">
                  {t("auth.passwordStrength")}
                </Typography.Text>
                <Typography.Text strong aria-live="polite">
                  {passwordStrength.label}
                </Typography.Text>
              </div>
              <div className="flex gap-1.5" aria-hidden>
                {[0, 1, 2, 3].map((level) => (
                  <span
                    key={level}
                    className="h-1 flex-1 rounded-full motion-safe:transition-colors"
                    style={{
                      backgroundColor:
                        level <= passwordStrength.level
                          ? passwordStrength.color
                          : "var(--color-border-separator)",
                    }}
                  />
                ))}
              </div>
            </div>
          )}

          <Form.Item
            name="confirmPassword"
            label={t("auth.confirmPasswordLabel") || "Confirm Password"}
            dependencies={["newPassword"]}
            rules={[
              { required: true, message: t("auth.confirmPasswordRequired") },
              ({ getFieldValue }) => ({
                validator(_, value) {
                  if (!value || getFieldValue("newPassword") === value) {
                    return Promise.resolve();
                  }
                  return Promise.reject(
                    new Error(t("auth.passwordsDoNotMatch"))
                  );
                },
              }),
            ]}
          >
            <Input.Password autoComplete="new-password" />
          </Form.Item>
        </Form>
      </Modal>

      {/* Delete Account Confirmation Modal */}
      <DeleteAccountModal
        open={isDeleteModalOpen}
        onOk={handleDeleteAccount}
        onCancel={() => setIsDeleteModalOpen(false)}
        loading={isLoading}
        disabled={isAdminOrSuperAdmin || isCasUser}
      />

      {/* OAuth Linked Accounts */}
      {user && isOAuthLoginEnabled && (
        <div className="w-full mt-4">
          <OAuthAccountsSection providers={oauthConfig?.providers ?? []} />
        </div>
      )}
    </Flex>
  );
}
