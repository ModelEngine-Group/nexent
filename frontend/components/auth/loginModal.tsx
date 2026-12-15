// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import { useCallback, useState, useEffect, useContext } from "react";
import { useTranslation } from "react-i18next";
import {
  Modal,
  Form,
  Input,
  Button,
  Typography,
  Space,
  Divider,
  Alert,
} from "antd";
import { UserRound, LockKeyhole, Github, Link2, KeyRound } from "lucide-react";
import { usePathname, useRouter, useSearchParams } from "next/navigation";

import { useAuthenticationContext } from "@/components/providers/AuthenticationProvider";
import { useDeployment } from "@/components/providers/deploymentProvider";
import { getEffectiveRoutePath } from "@/lib/auth";
import { NotFoundRouteContext } from "@/lib/notFoundRoute";
import { forcedLoginService } from "@/services/forcedLoginService";
import { oauthService } from "@/services/oauthService";
import { casService, CasConfig } from "@/services/casService";
import log from "@/lib/logger";

const { Text } = Typography;

const providerIconMap: Record<string, React.ReactNode> = {
  github: <Github size={18} />,
};

function OAuthLoginButtons() {
  const { t } = useTranslation("common");
  const [providers, setProviders] = useState<
    Array<{ name: string; display_name: string; icon: string }>
  >([]);

  useEffect(() => {
    oauthService.getConfig().then((config) => {
      setProviders(config.login_mode === "disabled" ? [] : config.providers);
    });
  }, []);

  if (providers.length === 0) return null;

  return (
    <div className="mt-2 mb-2">
      <Divider plain>{t("auth.oauthDivider") || "or"}</Divider>
      <div className="flex flex-col gap-2">
        {providers.map((provider) => (
          <Button
            key={provider.name}
            block
            size="large"
            icon={providerIconMap[provider.icon] || <Link2 size={18} />}
            onClick={() => oauthService.startOAuthLogin(provider.name)}
          >
            {t("auth.oauthLogin", { provider: provider.display_name }) ||
              `${provider.display_name} Login`}
          </Button>
        ))}
      </div>
    </div>
  );
}

function CasLoginButton() {
  const { t } = useTranslation("common");
  const [config, setConfig] = useState<CasConfig | null>(null);

  useEffect(() => {
    let cancelled = false;
    casService.getConfig().then((nextConfig) => {
      if (!cancelled) setConfig(nextConfig);
    });

    return () => {
      cancelled = true;
    };
  }, []);

  if (!config?.enabled || config.login_mode !== "button") return null;

  return (
    <div className="mt-2 mb-2">
      <Button
        block
        size="large"
        icon={<KeyRound size={18} />}
        onClick={() => casService.startLogin()}
      >
        {t("auth.casLogin", { provider: config.display_name }) ||
          `${config.display_name} Login`}
      </Button>
    </div>
  );
}

/**
 * LoginModal Component
 * Handles user authentication through a modal interface
 * Supports both regular login and session expiration scenarios
 */
export function LoginModal() {
  // Authentication state and methods from useAuth hook
  const {
    isLoginModalOpen,
    isAuthenticated,
    closeLoginModal,
    openRegisterModal,
    login,
    authServiceUnavailable,
  } = useAuthenticationContext();
  const { isSpeedMode, enableInvitation } = useDeployment();

  const router = useRouter();
  const pathname = usePathname();
  const searchParams = useSearchParams();
  const isNotFound = useContext(NotFoundRouteContext);
  const [form] = Form.useForm();
  const [isLoading, setIsLoading] = useState(false);
  const [emailError, setEmailError] = useState("");
  const [passwordError, setPasswordError] = useState(false);
  const [oauthError, setOauthError] = useState<string | null>(null);
  const { t } = useTranslation("common");

  const getOAuthLoginErrorMessage = useCallback(
    (error: string) => {
      const key = `auth.oauthErrors.${error}`;
      const translated = t(key);
      if (translated !== key) {
        return translated;
      }
      return t("auth.oauthLoginFailedGeneric");
    },
    [t]
  );

  useEffect(() => {
    if (isNotFound) return;
    const error = searchParams.get("oauth_error");
    if (error) {
      if (!isAuthenticated) {
        forcedLoginService.suppressOAuthAutoLogin();
      }
      setOauthError(getOAuthLoginErrorMessage(error));
      router.replace("/");
    }
  }, [searchParams, router, getOAuthLoginErrorMessage, isAuthenticated, isNotFound]);

  const resetForm = () => {
    setEmailError("");
    setPasswordError(false);
    setOauthError(null);
    form.resetFields();
  };

  const handleEmailChange = () => {
    if (emailError) {
      setEmailError("");
      form.setFields([
        {
          name: "email",
          errors: [],
        },
      ]);
    }
  };

  const handlePasswordChange = () => {
    if (passwordError) {
      setPasswordError(false);
    }
  };

  /**
   * Handles form submission for user login
   * @param values - Object containing email and password
   */
  const handleSubmit = async (values: { email: string; password: string }) => {
    // Clear previous error states
    setEmailError("");
    setPasswordError(false);
    setIsLoading(true);

    try {
      // Attempt to login with provided credentials
      await login(values.email, values.password);

      setTimeout(() => {
        // Close the login modal after successful login
        closeLoginModal();
      }, 200);
    } catch (error: any) {
      log.error("Login failed", error);
      // Clear email error and set password error flag
      setEmailError("");
      setPasswordError(true);

      // Handle backend errors based on HTTP status code
      const httpStatusCode = error?.code;

      // Check if error is due to server timeout or auth service unavailability
      if (httpStatusCode === 500 || httpStatusCode === 503) {
        // Display server error message in password field
        form.setFields([
          {
            name: "password",
            errors: [t("auth.authServiceUnavailable")],
            value: values.password,
          },
        ]);
      } else if (httpStatusCode === 401) {
        // HTTP 401 Unauthorized - Invalid credentials
        form.setFields([
          {
            name: "email",
            errors: [""],
            value: values.email,
          },
          {
            name: "password",
            errors: [t("auth.invalidCredentials")],
            value: values.password,
          },
        ]);
      } else {
        // Display invalid credentials error for other cases
        form.setFields([
          {
            name: "email",
            errors: [""],
            value: values.email,
          },
          {
            name: "password",
            errors: [t("auth.invalidCredentials")],
            value: values.password,
          },
        ]);
      }
    } finally {
      // Always reset loading state
      setIsLoading(false);
    }
  };

  /**
   * Handles transition from login to registration modal
   * Resets form and opens registration modal
   */
  const handleRegisterClick = () => {
    resetForm();
    closeLoginModal();
    openRegisterModal();
  };

  /**
   * Handles modal cancellation
   * Resets form and handles session expiration scenarios
   */
  const handleCancel = () => {
    resetForm();
    closeLoginModal();

    // If user manually cancels login from a protected page,
    // redirect back to home instead of keeping them on the restricted page
    if (!isAuthenticated && !isSpeedMode) {
      const effectivePath = pathname ? getEffectiveRoutePath(pathname) : "/";
      if (effectivePath !== "/") {
        router.push("/");
      }
    }
  };

  return (
    <Modal
      title={
        <div className="text-center text-xl font-bold mt-3">
          {t("auth.loginTitle")}
        </div>
      }
      open={isLoginModalOpen}
      onCancel={handleCancel}
      footer={null}
      width={420}
      centered
      destroyOnHidden
      closable={true}
    >
      <div className="relative bg-white p-4 rounded-lg">
        <Form
          id="login-form"
          name="localLogin"
          form={form}
          layout="vertical"
          onFinish={handleSubmit}
          className="mt-6"
          autoComplete="off"
        >
          {oauthError && (
            <Alert
              title={oauthError}
              type="error"
              showIcon
              closable
              onClose={() => setOauthError(null)}
              className="mb-4"
            />
          )}
          {/* Account input field */}
          <Form.Item
            name="email"
            label={t("auth.loginIdentifierLabel")}
            validateStatus={emailError ? "error" : ""}
            help={emailError}
            rules={[
              {
                required: true,
                whitespace: true,
                message: t("auth.loginIdentifierRequired"),
              },
            ]}
          >
            <Input
              prefix={<UserRound className="text-gray-400" size={16} />}
              placeholder={t("auth.loginIdentifierPlaceholder")}
              autoComplete="username"
              onChange={handleEmailChange}
              size="large"
            />
          </Form.Item>

          {/* Password input field */}
          <Form.Item
            name="password"
            label={t("auth.passwordLabel")}
            validateStatus={passwordError ? "error" : ""}
            help={
              passwordError || authServiceUnavailable
                ? authServiceUnavailable
                  ? t("auth.authServiceUnavailable")
                  : t("auth.invalidCredentials")
                : ""
            }
            rules={[{ required: true, message: t("auth.passwordRequired") }]}
          >
            <Input.Password
              prefix={<LockKeyhole className="text-gray-400" size={16} />}
              placeholder={t("auth.passwordRequired")}
              onChange={handlePasswordChange}
              size="large"
              status={passwordError ? "error" : ""}
            />
          </Form.Item>

          {/* Submit button */}
          <Form.Item>
            <Button
              type="primary"
              htmlType="submit"
              loading={isLoading}
              block
              size="large"
              className="mt-2"
              disabled={authServiceUnavailable}
            >
              {isLoading ? t("auth.loggingIn") : t("auth.login")}
            </Button>
          </Form.Item>

          {isLoginModalOpen && !isAuthenticated && !isSpeedMode && (
            <CasLoginButton />
          )}

          {/* OAuth login section */}
          <OAuthLoginButtons />

          {/* Registration link section (hidden when opened from session expired
              flow or when invitation registration is disabled) */}
          {enableInvitation && (
            <div className="text-center">
              <Space>
                <Text type="secondary">{t("auth.noAccount")}</Text>
                <Button
                  type="link"
                  onClick={handleRegisterClick}
                  className="p-0"
                >
                  {t("auth.registerNow")}
                </Button>
              </Space>
            </div>
          )}
        </Form>
      </div>
    </Modal>
  );
}
