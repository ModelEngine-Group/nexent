// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Alert,
  Button,
  Card,
  ConfigProvider,
  App,
  Empty,
  Pagination,
  type TableColumnsType,
  Input,
  InputNumber,
  type InputNumberProps,
  Modal,
  Popconfirm,
  Select,
  Table,
  Tag,
} from "antd";
import { FilePenLine, Plus, Trash2 } from "lucide-react";
import styles from "./SandboxNetworkAllowlist.module.css";
import { useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";

import {
  getSandboxNetworkAllowlist,
  saveSandboxNetworkAllowlist,
} from "@/services/systemConfigurationService";
import type {
  SandboxNetworkAllowlist as Allowlist,
  SandboxNetworkChange,
  SandboxNetworkRule,
} from "@/types/systemConfiguration";

export const SANDBOX_ALLOWLIST_QUERY_KEY = ["sandboxNetworkAllowlist"] as const;

type DraftRule = Omit<SandboxNetworkRule, "port"> & { port: number | string };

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
  const [open, setOpen] = useState(false);
  return (
    <>
      <Card
        size="small"
        style={{ marginTop: 16 }}
        title={t("systemConfig.sandbox.title")}
      >
        <div className={styles.setting}>
          <span>{t("systemConfig.sandbox.allowlist")}</span>
          <span className="text-[var(--color-text-secondary)]">
            {t("systemConfig.sandbox.description")}
          </span>
          <Button onClick={() => setOpen(true)}>
            {t("systemConfig.sandbox.configure")}
          </Button>
        </div>
      </Card>
      {open && <AllowlistEditor onClose={() => setOpen(false)} />}
    </>
  );
}

type Draft = {
  snapshot: Allowlist;
  index: number | null;
  rule: DraftRule;
};
type TableRow = DraftRule & { index: number | null };

function AllowlistEditor({ onClose }: { onClose: () => void }) {
  const { t } = useTranslation("common");
  const { modal } = App.useApp();
  const queryClient = useQueryClient();
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(10);
  const [draft, setDraft] = useState<Draft | null>(null);
  const [touched, setTouched] = useState(false);
  const [version, setVersion] = useState(0);
  const [degraded, setDegraded] = useState(false);
  const pane = useRef<HTMLDivElement>(null);
  const saving = useMutation({
    mutationFn: (change: SandboxNetworkChange) =>
      saveSandboxNetworkAllowlist(change),
    onMutate: () =>
      queryClient.cancelQueries({ queryKey: SANDBOX_ALLOWLIST_QUERY_KEY }),
    onSuccess: (result, change) => {
      setDegraded(result.notification === "degraded");
      setDraft(null);
      setVersion(result.desired_version);
      const last = Math.max(1, Math.ceil(result.total / pageSize));
      setPage(change.action === "add" ? last : Math.min(page, last));
    },
  });
  const queryKey = [...SANDBOX_ALLOWLIST_QUERY_KEY, page, pageSize, version];
  const { data, error, isFetching, refetch } = useQuery({
    queryKey,
    enabled: !saving.isPending,
    gcTime: 0,
    retry: false,
    queryFn: async ({ signal }) => {
      const result = await getSandboxNetworkAllowlist(page, pageSize, signal);
      const current = queryClient.getQueryData<Allowlist>(queryKey);
      if (
        !Array.isArray(result?.rules) ||
        !Number.isSafeInteger(result.desired_version) ||
        result.desired_version < version ||
        !Number.isSafeInteger(result.total) ||
        result.total < 0 ||
        result.page !== page ||
        result.page_size !== pageSize ||
        result.rules.length !==
          Math.min(pageSize, Math.max(0, result.total - (page - 1) * pageSize))
      ) {
        throw new Error("Invalid sandbox allowlist page");
      }
      return current && current.desired_version > result.desired_version
        ? current
        : result;
    },
    refetchInterval: ({ state }) =>
      state.data?.network_mode === "restricted" ? 5000 : false,
    refetchOnWindowFocus: "always",
  });
  // Keep row positions tied to the revision that was visible when editing began.
  const displayed = draft?.snapshot ?? data;
  const total = displayed?.total ?? 0;
  const adding = draft?.index === null;
  const paged = total > pageSize || total > 10;
  const pending = saving.isPending;
  const blocked = !!draft || pending || !data || !!error;
  const code = (saving.error as { code?: string | number } | null)?.code;
  const conflict =
    code === "ALLOWLIST_VERSION_CONFLICT" ||
    !!(
      draft &&
      data &&
      draft.snapshot.desired_version !== data.desired_version
    );
  const status = data && policyStatus(data);
  const offset = (page - 1) * pageSize;
  const rows: TableRow[] = (displayed?.rules ?? []).map((rule, i) => ({
    ...rule,
    index: offset + i,
  }));
  if (draft) {
    const row = { ...draft.rule, index: draft.index };
    if (adding) rows.push(row);
    else rows[draft.index! - offset] = row;
  }
  // Another administrator may have removed the last page during a refresh.
  if (data && !draft && offset >= total && page > 1) {
    setPage(Math.max(1, Math.ceil(total / pageSize)));
  }
  useEffect(() => {
    if (pane.current) pane.current.scrollTop = 0;
  }, [page, pageSize]);
  const editingIndex = draft?.index;
  useEffect(() => {
    if (editingIndex !== undefined) {
      const input = pane.current?.querySelector<HTMLInputElement>(
        "input[data-address]"
      );
      input?.focus({ preventScroll: true });
      input?.closest("tr")?.scrollIntoView?.({ block: "nearest" });
    }
  }, [editingIndex]);

  function begin(row?: TableRow) {
    if (!data || blocked) return;
    saving.reset();
    setTouched(false);
    const rule: DraftRule = row
      ? {
          type: row.type,
          address: row.address,
          port: row.port,
          remark: row.remark,
        }
      : { type: "domain", address: "", port: 443 };
    setDraft({
      snapshot: data,
      index: row?.index ?? null,
      rule,
    });
  }
  function cancel() {
    saving.reset();
    setDraft(null);
    if (conflict) void refetch();
  }
  function close() {
    if (draft) {
      modal.confirm({
        centered: true,
        title: t("systemConfig.sandbox.discard"),
        okText: t("systemConfig.sandbox.discardOk"),
        cancelText: t("systemConfig.sandbox.keep"),
        okButtonProps: { danger: true },
        onOk: onClose,
      });
    } else onClose();
  }
  function update(change: Partial<DraftRule>) {
    if (change.address !== undefined || change.type) setTouched(true);
    if (saving.isError && !conflict) saving.reset();
    setDraft((old) => old && { ...old, rule: { ...old.rule, ...change } });
  }
  const rule = draft?.rule;
  const invalid = rule && !isValidAddress(rule.address, rule.type);
  const portError =
    rule &&
    (!/^\d+$/.test(String(rule.port)) ||
      Number(rule.port) < 1 ||
      Number(rule.port) > 65535);
  const duplicate =
    code === "ALLOWLIST_DUPLICATE" ||
    !!(
      rule &&
      displayed?.rules.some(
        (saved, i) =>
          offset + i !== draft?.index &&
          saved.address ===
            rule.address.trim().toLowerCase().replace(/\.$/, "") &&
          saved.port === Number(rule.port)
      )
    );
  const addressError = invalid
    ? touched || rule.address
      ? t(
          rule.type === "ip"
            ? "systemConfig.sandbox.invalidIp"
            : "systemConfig.sandbox.invalidDomain"
        )
      : ""
    : duplicate
      ? t("systemConfig.sandbox.duplicate")
      : "";
  function submit() {
    if (!draft || !rule || conflict) return;
    setTouched(true);
    if (invalid || portError || duplicate) return;
    const value = {
      ...rule,
      address: rule.address.trim(),
      port: Number(rule.port),
    };
    saving.mutate(
      draft.index === null
        ? {
            expected_version: draft.snapshot.desired_version,
            action: "add",
            rule: value,
          }
        : {
            expected_version: draft.snapshot.desired_version,
            action: "update",
            index: draft.index,
            rule: value,
          }
    );
  }
  function field(key: "type" | "address" | "port" | "remark") {
    const title = t(`systemConfig.sandbox.${key}`);
    return {
      key,
      title,
      onCell: () => ({ className: styles.field, "data-label": title }),
    };
  }
  const columns: TableColumnsType<TableRow> = [
    {
      ...field("type"),
      width: 112,
      render: (_, row) =>
        row.index === draft?.index ? (
          <Select
            aria-label={t("systemConfig.sandbox.type")}
            disabled={pending}
            style={{ width: "100%" }}
            value={row.type}
            options={[
              { value: "domain", label: t("systemConfig.sandbox.domain") },
              { value: "ip", label: "IP" },
            ]}
            onChange={(type) => update({ type })}
          />
        ) : row.type === "ip" ? (
          "IP"
        ) : (
          t("systemConfig.sandbox.domain")
        ),
    },
    {
      ...field("address"),
      width: 242,
      render: (_, row) =>
        row.index === draft?.index ? (
          <>
            <Input
              data-address=""
              aria-label={t("systemConfig.sandbox.address")}
              value={row.address}
              aria-invalid={!!addressError}
              status={addressError ? "error" : undefined}
              disabled={pending}
              onBlur={() => setTouched(true)}
              onChange={(e) => update({ address: e.target.value })}
            />
            {addressError && (
              <div className={styles.error} role="alert">
                {addressError}
              </div>
            )}
          </>
        ) : (
          row.address
        ),
    },
    {
      ...field("port"),
      width: 148,
      render: (_, row) =>
        row.index === draft?.index ? (
          <>
            <PortInput
              aria-label={t("systemConfig.sandbox.port")}
              value={row.port}
              disabled={pending}
              status={portError ? "error" : undefined}
              aria-invalid={!!portError}
              onChange={(port) => update({ port: port ?? "" })}
            />
            {portError && (
              <div className={styles.error} role="alert">
                {t("systemConfig.sandbox.invalidPort")}
              </div>
            )}
          </>
        ) : (
          row.port
        ),
    },
    {
      ...field("remark"),
      render: (_, row) =>
        row.index === draft?.index ? (
          <Input
            aria-label={t("systemConfig.sandbox.remark")}
            maxLength={256}
            disabled={pending}
            value={row.remark ?? ""}
            onChange={(e) => update({ remark: e.target.value })}
          />
        ) : (
          row.remark || "—"
        ),
    },
    {
      title: t("systemConfig.sandbox.actions"),
      key: "actions",
      width: 146,
      render: (_, row) => (
        <div className={styles.actions}>
          {row.index === draft?.index ? (
            <>
              <Button
                type="link"
                loading={pending}
                disabled={conflict || !!error}
                onClick={submit}
              >
                {t("systemConfig.sandbox.save")}
              </Button>
              <Button type="link" disabled={pending} onClick={cancel}>
                {t("systemConfig.sandbox.cancel")}
              </Button>
            </>
          ) : (
            <>
              <Button type="link" disabled={blocked} onClick={() => begin(row)}>
                {t("systemConfig.sandbox.edit")}
              </Button>
              <Popconfirm
                key={data?.desired_version}
                disabled={blocked}
                title={t("systemConfig.sandbox.removeWarning")}
                description={row.address + " (" + row.port + ")"}
                okText={t("systemConfig.sandbox.remove")}
                cancelText={t("systemConfig.sandbox.cancel")}
                okButtonProps={{ danger: true }}
                onConfirm={() =>
                  saving.mutate({
                    action: "delete",
                    index: row.index!,
                    expected_version: data!.desired_version,
                  })
                }
              >
                <Button type="link" danger disabled={blocked}>
                  {t("systemConfig.sandbox.remove")}
                </Button>
              </Popconfirm>
            </>
          )}
        </div>
      ),
    },
  ];
  const clearDisabled = blocked || !total;
  return (
    <Modal
      open
      centered
      width={900}
      mask={{ closable: false }}
      onCancel={close}
      closable={!pending}
      keyboard={!pending}
      title={t("systemConfig.sandbox.allowlist")}
      styles={{
        container: { padding: 24 },
        header: { marginBottom: 16 },
        footer: { marginTop: 20 },
      }}
      footer={
        <Button disabled={pending} onClick={close}>
          {t("systemConfig.sandbox.close")}
        </Button>
      }
    >
      <Alert showIcon type="info" title={t("systemConfig.sandbox.hint")} />
      {error && (
        <Alert
          type="error"
          showIcon
          title={t("systemConfig.sandbox.loadFailed")}
          action={
            <Button loading={isFetching} onClick={() => void refetch()}>
              {t("systemConfig.sandbox.retry")}
            </Button>
          }
        />
      )}
      {conflict ? (
        <Alert
          type="warning"
          showIcon
          title={t("systemConfig.sandbox.changed")}
          action={
            !draft && (
              <Button onClick={cancel}>
                {t("systemConfig.sandbox.retry")}
              </Button>
            )
          }
        />
      ) : (
        saving.isError &&
        !duplicate && (
          <Alert
            type="error"
            showIcon
            title={t(
              code === "ALLOWLIST_LIMIT"
                ? "systemConfig.sandbox.limit"
                : code === 422
                  ? "systemConfig.sandbox.invalid"
                  : "systemConfig.sandbox.saveFailed"
            )}
          />
        )
      )}
      {degraded && (
        <Alert
          showIcon
          type="warning"
          title={t("systemConfig.sandbox.notificationFailed")}
        />
      )}
      <div className={styles.tools}>
        {draft && (
          <span className={styles.editing}>
            <FilePenLine size={15} />
            {t("systemConfig.sandbox.editing")}
          </span>
        )}
        {status && status !== "applied" && (
          <Tag>{t(`systemConfig.sandbox.status.${status}`)}</Tag>
        )}
        <div className={styles.buttons}>
          <Button
            type="primary"
            icon={<Plus size={16} />}
            disabled={blocked || total >= 1000}
            onClick={() => begin()}
          >
            {t("systemConfig.sandbox.add")}
          </Button>
          <Popconfirm
            key={data?.desired_version}
            disabled={clearDisabled}
            title={t("systemConfig.sandbox.clearWarning")}
            description={t("systemConfig.sandbox.clearDescription")}
            okText={t("systemConfig.sandbox.clear")}
            cancelText={t("systemConfig.sandbox.cancel")}
            okButtonProps={{ danger: true }}
            onConfirm={() =>
              saving.mutate({
                action: "clear",
                expected_version: data!.desired_version,
              })
            }
          >
            <Button disabled={clearDisabled} danger icon={<Trash2 size={15} />}>
              {t("systemConfig.sandbox.clear")}
            </Button>
          </Popconfirm>
        </div>
      </div>
      <div
        ref={pane}
        className={styles.pane}
        data-paged={paged}
        style={
          paged
            ? {
                minHeight: `min(var(--available), ${Math.max(260, 48 + 53 * Math.min(pageSize, total))}px)`,
              }
            : undefined
        }
      >
        <Table<TableRow>
          size="small"
          bordered
          columns={columns}
          dataSource={rows}
          rowKey={(row) => row.index ?? "new"}
          pagination={false}
          loading={isFetching && !data}
          tableLayout="fixed"
          styles={{
            body: {
              cell: {
                padding: paged ? "11px 12px" : "14px 12px",
              },
            },
            header: { cell: { padding: 12 } },
          }}
          locale={{
            emptyText: (
              <Empty
                image={Empty.PRESENTED_IMAGE_SIMPLE}
                description={t("systemConfig.sandbox.empty")}
              />
            ),
          }}
        />
      </div>
      {paged && (
        <div className={styles.pagination}>
          <span aria-live="polite">
            {t("systemConfig.sandbox.total", { total })}
          </span>
          <Pagination
            size="small"
            pageSize={pageSize}
            current={page}
            total={total}
            showLessItems
            disabled={!!draft || pending}
            onChange={(index, size) => {
              saving.reset();
              setPageSize(size);
              setPage(size === pageSize ? index : 1);
            }}
            pageSizeOptions={[5, 10, 20, 50]}
            showSizeChanger
          />
        </div>
      )}
    </Modal>
  );
}
