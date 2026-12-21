// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Alert,
  Button,
  Card,
  ConfigProvider,
  Form,
  Input,
  InputNumber,
  type InputNumberProps,
  Modal,
  Popconfirm,
  Select,
  Space,
  Table,
  Tag,
} from "antd";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import {
  getSandboxNetworkAllowlist,
  saveSandboxNetworkAllowlist,
} from "@/services/systemConfigurationService";
import type {
  SandboxNetworkAllowlist as Allowlist,
  SandboxNetworkRule,
} from "@/types/systemConfiguration";

export const SANDBOX_ALLOWLIST_QUERY_KEY = ["sandboxNetworkAllowlist"] as const;

type DraftRule = Omit<SandboxNetworkRule, "port"> & { port: number | string };

// Reserve one line below the control for the validation message.
const fieldStyle = { minHeight: 56, marginBottom: 0 };

function PortInput({ value, onChange, ...props }: InputNumberProps) {
  // Keep the typed draft for validation, including text that InputNumber
  // would otherwise discard or clamp when the field loses focus.
  return (
    <ConfigProvider
      theme={{ components: { InputNumber: { handleVisible: true } } }}
    >
      <InputNumber
        {...props}
        className="!w-full"
        inputMode="numeric"
        controls
        min={1}
        max={65535}
        step={1}
        value={value}
        changeOnBlur={false}
        formatter={() => String(value ?? "")}
        onInput={onChange}
        onStep={onChange}
      />
    </ConfigProvider>
  );
}

function policyStatus(data: Allowlist): Allowlist["status"] {
  if (data.network_mode !== "restricted") return "inactive";
  if (
    data.status === "applied" &&
    data.applied_version !== data.desired_version
  ) {
    return "pending";
  }
  return data.status;
}

function isValidAddress(
  raw: string,
  type: SandboxNetworkRule["type"]
): boolean {
  const value = raw.trim().toLowerCase();
  if (type === "domain") {
    const domain = value.replace(/\.$/, "");
    const labels = domain.split(".");
    return (
      domain.length <= 253 &&
      labels.length > 1 &&
      !/^\d+$/.test(labels[labels.length - 1]) &&
      labels.every((label) =>
        /^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$/.test(label)
      )
    );
  }
  if (/^(?:0|[1-9]\d{0,2})(?:\.(?:0|[1-9]\d{0,2})){3}$/.test(value)) {
    return value.split(".").every((part) => Number(part) <= 255);
  }
  if (!value.includes(":") || !/^[\da-f:.]+$/.test(value)) return false;
  try {
    return Boolean(new URL(`http://[${value}]/`).hostname);
  } catch {
    return false;
  }
}

export function SandboxNetworkAllowlist() {
  const { t } = useTranslation("common");
  const queryClient = useQueryClient();
  const [form] = Form.useForm<{ rules: DraftRule[] }>();
  const validateAddress = (index: number) => {
    // Dependency validation skips untouched fields loaded from a saved list.
    void form.validateFields([["rules", index, "address"]]).catch(() => {
      // Form.Item displays the validation message in this row.
    });
  };
  const [editingVersion, setEditingVersion] = useState<number | null>(null);
  const cancelReads = () =>
    queryClient.cancelQueries({
      queryKey: SANDBOX_ALLOWLIST_QUERY_KEY,
      exact: true,
    });
  const save = useMutation({
    mutationFn: ({
      version,
      rules,
    }: {
      version: number;
      rules: SandboxNetworkRule[];
    }) => saveSandboxNetworkAllowlist(version, rules),
    onMutate: cancelReads,
    onSuccess: async (result) => {
      await cancelReads();
      queryClient.setQueryData<Allowlist>(
        SANDBOX_ALLOWLIST_QUERY_KEY,
        (current) =>
          current && current.desired_version > result.desired_version
            ? current
            : result
      );
      setEditingVersion(null);
    },
  });
  const { data, error, isPending, refetch } = useQuery({
    queryKey: SANDBOX_ALLOWLIST_QUERY_KEY,
    enabled: !save.isPending,
    queryFn: async ({ signal }) => {
      const policy = await getSandboxNetworkAllowlist(signal);
      if (
        !Array.isArray(policy?.rules) ||
        !Number.isSafeInteger(policy.desired_version)
      ) {
        throw new Error("Invalid sandbox allowlist response");
      }
      // The same revision may lose its receipt. Only discard older revisions.
      const current = queryClient.getQueryData<Allowlist>(
        SANDBOX_ALLOWLIST_QUERY_KEY
      );
      return current && current.desired_version > policy.desired_version
        ? current
        : policy;
    },
    refetchInterval: ({ state }) =>
      state.data?.network_mode === "restricted" ? 5000 : false,
    refetchIntervalInBackground: false,
    refetchOnWindowFocus: "always",
  });
  const status = data && policyStatus(data);

  return (
    <>
      <Card
        title={t("systemConfig.sandbox.title")}
        size="small"
        className="mt-4"
      >
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <div>{t("systemConfig.sandbox.allowlist")}</div>
            {data && !error && (
              <Space wrap>
                {t("systemConfig.sandbox.count", {
                  total: data.rules.length,
                  active: status === "applied" ? data.rules.length : 0,
                })}
                {status !== "applied" && (
                  <Tag>{t(`systemConfig.sandbox.status.${status}`)}</Tag>
                )}
              </Space>
            )}
          </div>
          <Button
            loading={isPending}
            disabled={!data || !!error}
            onClick={() => {
              if (!data || error) return;
              save.reset();
              form.setFieldsValue({
                rules: data.rules.map((rule) => ({ ...rule })),
              });
              setEditingVersion(data.desired_version);
            }}
          >
            {t("systemConfig.sandbox.configure")}
          </Button>
        </div>
        {error && (
          <Alert
            type="error"
            showIcon
            title={t("systemConfig.sandbox.loadFailed")}
            action={
              <Button onClick={() => void refetch()}>
                {t("systemConfig.retry")}
              </Button>
            }
          />
        )}
        {data?.notification === "degraded" && (
          <Alert
            showIcon
            type="warning"
            title={t("systemConfig.sandbox.notificationFailed")}
          />
        )}
      </Card>
      <Modal
        open={editingVersion !== null}
        title={t("systemConfig.sandbox.allowlist")}
        width={900}
        styles={{ body: { maxHeight: "65vh", overflowY: "auto" } }}
        centered
        okText={t("systemConfig.sandbox.save")}
        cancelText={t("common.cancel")}
        onOk={() => form.submit()}
        onCancel={() => setEditingVersion(null)}
        confirmLoading={save.isPending}
        cancelButtonProps={{ disabled: save.isPending }}
        closable={!save.isPending}
        mask={{ closable: false }}
        keyboard={!save.isPending}
      >
        <Alert showIcon type="info" title={t("systemConfig.sandbox.hint")} />
        {editingVersion !== null &&
          data &&
          data.desired_version > editingVersion && (
            <Alert
              showIcon
              type="warning"
              title={t("systemConfig.sandbox.changed")}
            />
          )}
        {save.error && (
          <Alert showIcon type="error" title={save.error.message} />
        )}
        <Form
          form={form}
          disabled={save.isPending}
          className="mt-3"
          onFinish={({ rules }) => {
            if (editingVersion === null) return;
            save.mutate({
              version: editingVersion,
              rules: (rules ?? []).map((rule) => ({
                ...rule,
                port: Number(rule.port),
              })),
            });
          }}
        >
          <Form.List
            name="rules"
            rules={[
              {
                validator: (_, rules: DraftRule[] | undefined) => {
                  const pairs = (rules ?? [])
                    .filter((rule) => rule?.address && rule.port)
                    .map(({ address, port }) =>
                      JSON.stringify([
                        address.trim().toLowerCase().replace(/\.$/, ""),
                        Number(port),
                      ])
                    );
                  return new Set(pairs).size === pairs.length
                    ? Promise.resolve()
                    : Promise.reject(
                        new Error(t("systemConfig.sandbox.duplicate"))
                      );
                },
              },
            ]}
          >
            {(fields, { add, remove }, { errors }) => (
              <>
                <Table
                  dataSource={fields}
                  rowKey="key"
                  pagination={false}
                  scroll={{ x: 820 }}
                  styles={{ body: { cell: { verticalAlign: "top" } } }}
                  size="small"
                  columns={[
                    {
                      title: t("systemConfig.sandbox.type"),
                      width: 120,
                      render: (_, row) => (
                        <Form.Item
                          name={[row.name, "type"]}
                          style={fieldStyle}
                          rules={[{ required: true }]}
                        >
                          <Select
                            aria-label={t("systemConfig.sandbox.type")}
                            onChange={() => validateAddress(row.name)}
                            options={[
                              { value: "ip", label: "IP" },
                              {
                                value: "domain",
                                label: t("systemConfig.sandbox.domain"),
                              },
                            ]}
                          />
                        </Form.Item>
                      ),
                    },
                    {
                      title: t("systemConfig.sandbox.address"),
                      width: 242,
                      render: (_, row) => (
                        <Form.Item
                          name={[row.name, "address"]}
                          style={fieldStyle}
                          rules={[
                            ({ getFieldValue }) => ({
                              validator: async (
                                _,
                                value: string | undefined
                              ) => {
                                const type = getFieldValue([
                                  "rules",
                                  row.name,
                                  "type",
                                ]);
                                if (!isValidAddress(value ?? "", type)) {
                                  throw new Error(
                                    type === "ip"
                                      ? t("systemConfig.sandbox.invalidIp")
                                      : t("systemConfig.sandbox.invalidDomain")
                                  );
                                }
                              },
                            }),
                          ]}
                        >
                          <Input
                            aria-label={t("systemConfig.sandbox.address")}
                            maxLength={254}
                          />
                        </Form.Item>
                      ),
                    },
                    {
                      title: t("systemConfig.sandbox.port"),
                      width: 178,
                      render: (_, row) => (
                        <Form.Item
                          name={[row.name, "port"]}
                          style={fieldStyle}
                          rules={[
                            {
                              validator: async (
                                _,
                                value: DraftRule["port"]
                              ) => {
                                if (
                                  !/^\d+$/.test(String(value)) ||
                                  Number(value) < 1 ||
                                  Number(value) > 65535
                                ) {
                                  throw new Error(
                                    t("systemConfig.sandbox.invalidPort")
                                  );
                                }
                              },
                            },
                          ]}
                        >
                          <PortInput
                            aria-label={t("systemConfig.sandbox.port")}
                          />
                        </Form.Item>
                      ),
                    },
                    {
                      title: t("systemConfig.sandbox.remark"),
                      render: (_, row) => (
                        <Form.Item
                          name={[row.name, "remark"]}
                          style={fieldStyle}
                        >
                          <Input
                            aria-label={t("systemConfig.sandbox.remark")}
                            maxLength={256}
                          />
                        </Form.Item>
                      ),
                    },
                    {
                      key: "remove",
                      width: 100,
                      render: (_, row) => (
                        <Popconfirm
                          title={t("systemConfig.sandbox.removeWarning")}
                          okText={t("systemConfig.sandbox.remove")}
                          cancelText={t("common.cancel")}
                          okButtonProps={{ danger: true }}
                          onConfirm={() => remove(row.name)}
                        >
                          <Button type="link" danger>
                            {t("systemConfig.sandbox.remove")}
                          </Button>
                        </Popconfirm>
                      ),
                    },
                  ]}
                />
                <Form.ErrorList errors={errors} />
                <Space className="mt-3">
                  <Button onClick={() => add({ type: "domain", port: 443 })}>
                    {t("systemConfig.sandbox.add")}
                  </Button>
                  <Popconfirm
                    title={t("systemConfig.sandbox.clearWarning")}
                    okText={t("systemConfig.sandbox.clear")}
                    cancelText={t("common.cancel")}
                    okButtonProps={{ danger: true }}
                    disabled={!fields.length}
                    onConfirm={() => remove(fields.map((field) => field.name))}
                  >
                    <Button danger disabled={!fields.length}>
                      {t("systemConfig.sandbox.clear")}
                    </Button>
                  </Popconfirm>
                </Space>
              </>
            )}
          </Form.List>
        </Form>
      </Modal>
    </>
  );
}
