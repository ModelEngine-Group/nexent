// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import { useEffect, useState } from "react";
import { Alert, Button, Card, Form, Input, Spin, Typography } from "antd";
import { LockKeyhole } from "lucide-react";
import { useTranslation } from "react-i18next";

import { useAuthenticationContext } from "@/components/providers/AuthenticationProvider";
import { useAuthorizationContext } from "@/components/providers/AuthorizationProvider";
import { ErrorCode } from "@/const/errorCode";
import { withBasePath } from "@/lib/basePath";
import { authService } from "@/services/authService";

type PasswordValues = {
  currentPassword: string;
  newPassword: string;
  confirmPassword: string;
};

function goHome() {
  const locale = document.documentElement.lang === "en" ? "en" : "zh";
  window.location.replace(withBasePath("/" + locale));
}

export default function RequiredPasswordChangePage() {
  const { t } = useTranslation("common");
  const { isAuthenticated, isAuthChecking, logout } =
    useAuthenticationContext();
  const {
    user,
    error: authorizationError,
    refetch,
  } = useAuthorizationContext();
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    if (
      !isAuthChecking &&
      (!isAuthenticated || (user && !user.mustChangePassword))
    ) {
      goHome();
    }
  }, [isAuthChecking, isAuthenticated, user]);

  const submit = async ({ currentPassword, newPassword }: PasswordValues) => {
    setSubmitting(true);
    setError("");
    try {
      const result = await authService.updatePassword(
        currentPassword,
        newPassword
      );
      if (result.error) {
        const messages: Record<string, string> = {
          [ErrorCode.INVALID_CREDENTIALS]: "profile.invalidOldPassword",
          [ErrorCode.PASSWORD_WEAK]: "profile.passwordWeak",
          [ErrorCode.PASSWORD_SAME_AS_OLD]: "profile.passwordSameAsOld",
        };
        setError(
          t(
            messages[result.errorCode ?? ""] ??
              "auth.requiredPasswordChangeFailed"
          )
        );
      } else {
        goHome();
      }
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <main
      className="flex min-h-full w-full items-center justify-center bg-[var(--color-bg-1)] px-4 py-6 sm:py-10"
      aria-labelledby="password-change-title"
    >
      <Card
        className="w-full max-w-[420px]"
        classNames={{ body: "!p-6 sm:!p-8" }}
      >
        <header className="mb-6 text-center">
          <h1
            id="password-change-title"
            className="mb-2 text-xl font-bold text-[var(--color-text-primary)]"
          >
            {t("profile.changePassword")}
          </h1>
          <Typography.Text type="secondary">
            {t("auth.requiredPasswordChange")}
          </Typography.Text>
        </header>
        {!user?.mustChangePassword ? (
          authorizationError && isAuthenticated ? (
            <Alert
              type="error"
              showIcon
              title={t("common.unknownError")}
              action={
                <Button onClick={() => void refetch()}>
                  {t("common.retry")}
                </Button>
              }
            />
          ) : (
            <div className="flex justify-center py-8">
              <Spin />
            </div>
          )
        ) : (
          <>
            {error && (
              <Alert
                style={{ marginBottom: 16 }}
                type="error"
                showIcon
                title={error}
              />
            )}
            <Form<PasswordValues>
              layout="vertical"
              size="large"
              className="[&_.ant-form-item-label]:!pb-1"
              onFinish={submit}
              disabled={submitting}
            >
              <Form.Item
                name="currentPassword"
                label={t("profile.currentPassword")}
                rules={[
                  { required: true, message: t("auth.passwordRequired") },
                ]}
              >
                <Input.Password
                  prefix={
                    <LockKeyhole
                      size={16}
                      className="text-[var(--color-text-secondary)]"
                      aria-hidden
                    />
                  }
                  autoComplete="current-password"
                />
              </Form.Item>
              <Form.Item
                name="newPassword"
                label={t("profile.newPassword")}
                rules={[
                  { required: true, message: t("auth.passwordRequired") },
                  {
                    pattern: /^(?=.*[a-z])(?=.*[A-Z])(?=.*\d).{8,}$/,
                    message: t("auth.passwordStrengthError"),
                  },
                ]}
              >
                <Input.Password
                  prefix={
                    <LockKeyhole
                      size={16}
                      className="text-[var(--color-text-secondary)]"
                      aria-hidden
                    />
                  }
                  autoComplete="new-password"
                />
              </Form.Item>
              <Form.Item
                name="confirmPassword"
                label={t("auth.confirmPasswordLabel")}
                dependencies={["newPassword"]}
                rules={[
                  {
                    required: true,
                    message: t("auth.confirmPasswordRequired"),
                  },
                  ({ getFieldValue }) => ({
                    validator(_, value) {
                      return !value || getFieldValue("newPassword") === value
                        ? Promise.resolve()
                        : Promise.reject(
                            new Error(t("auth.passwordsDoNotMatch"))
                          );
                    },
                  }),
                ]}
              >
                <Input.Password
                  prefix={
                    <LockKeyhole
                      size={16}
                      className="text-[var(--color-text-secondary)]"
                      aria-hidden
                    />
                  }
                  autoComplete="new-password"
                />
              </Form.Item>
              <div className="grid gap-2">
                <Button
                  htmlType="submit"
                  type="primary"
                  block
                  loading={submitting}
                >
                  {t("common.save")}
                </Button>
                <Button type="text" block onClick={() => void logout()}>
                  {t("auth.logout")}
                </Button>
              </div>
            </Form>
          </>
        )}
      </Card>
    </main>
  );
}
