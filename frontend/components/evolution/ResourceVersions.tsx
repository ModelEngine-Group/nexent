// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { useAgentList } from "@/hooks/agent/useAgentList";
import { VersionContents } from "./VersionContents";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import {
  Alert,
  Button,
  Checkbox,
  Drawer,
  Empty,
  Flex,
  Popconfirm,
  Select,
  Spin,
  Tag,
} from "antd";
import {
  resourceRequest,
  type ResourceBinding,
  type ResourceKind,
  type Release,
  type ResourceFields,
  type Preview,
  type Decision,
} from "@/services/resourceVersionService";

export function ResourceDifference({ preview }: { preview: Preview }) {
  const { t } = useTranslation("common", { keyPrefix: "resourceVersions" });
  const text = (value: ResourceFields[string]) =>
    typeof value === "string"
      ? value
      : Object.entries(value || {})
          .map(([key, v]) => key + " · " + v)
          .join("\n");
  const fields = Object.keys(preview.after).filter(
    (key) => text(preview.before[key]) !== text(preview.after[key])
  );
  return (
    <div className="overflow-hidden rounded-lg border">
      <div className="grid grid-cols-2 bg-gray-50 text-sm font-medium">
        <div className="p-3">{t("before")}</div>
        <div className="p-3">{t("after")}</div>
      </div>
      {!fields.length && <div className="p-3 text-gray-500">{t("same")}</div>}
      {fields.map((key) => (
        <div key={key} className="border-t">
          <strong className="block px-3 pt-2">{t(key)}</strong>
          <div className="grid grid-cols-2 whitespace-pre-wrap break-words">
            <div className="min-w-0 p-3">
              {text(preview.before[key]) || "—"}
            </div>
            <div className="min-w-0 bg-green-50 p-3">
              {text(preview.after[key]) || "—"}
            </div>
          </div>
        </div>
      ))}
    </div>
  );
}

function Picker({
  agent,
  binding,
  notify,
}: {
  notify: (text: string) => void;
  agent: number;
  binding: ResourceBinding;
}) {
  const { t } = useTranslation("common", { keyPrefix: "resourceVersions" });
  const client = useQueryClient();
  const [id, select] = useState<number>();
  const [adopt, setAdopt] = useState<string[]>([]);
  const version = (key: number | null | undefined) =>
    binding.versions.find((v) => v.id === key);
  const label = (v?: Release) => (v ? "v" + v.number : t("legacy"));
  const target = version(id);
  const preview = useQuery({
    queryKey: [
      "resourcePreview",
      agent,
      binding.kind,
      binding.revision,
      id,
      target?.shared,
    ],
    queryFn: () =>
      resourceRequest<Preview>(agent, {
        action: "preview",
        binding,
        version: target!,
      }),
    enabled: !!target && !target.disabled,
    retry: false,
  });
  const save = useMutation({
    mutationFn: (action: Decision) =>
      resourceRequest(agent, {
        action,
        binding,
        version: target!,
        token: preview.data?.token,
        adopt,
      }),
    onSuccess: (_, action) => {
      notify(t(action === "apply" ? "saved" : "changed"));
      select(undefined);
      setAdopt([]);
      void client.invalidateQueries({ queryKey: ["resourceVersions", agent] });
      void client.invalidateQueries({
        queryKey: ["agentVersionDetail", agent, 0],
      });
    },
  });
  function control(action: Decision, disabled = false) {
    return (
      <Popconfirm
        title={t(action + "Confirm")}
        onConfirm={() => save.mutate(action)}
        disabled={disabled || save.isPending}
      >
        <Button
          type={action === "apply" ? "primary" : "default"}
          danger={action === "disable"}
          disabled={disabled || save.isPending}
        >
          {t(action)}
        </Button>
      </Popconfirm>
    );
  }
  return (
    <Flex vertical gap={12} className="rounded-lg border p-4">
      <Flex align="center" wrap gap={8}>
        <strong className="break-all">{binding.name}</strong>
        {binding.live_id === binding.draft_id ? (
          <Tag>
            {t("current")} {label(version(binding.draft_id))}
          </Tag>
        ) : (
          <>
            <Tag>
              {t("live")} {label(version(binding.live_id))}
            </Tag>
            <Tag color="blue">
              {t("draft")} {label(version(binding.draft_id))}
            </Tag>
          </>
        )}
      </Flex>
      {binding.versions.length ? (
        <Select
          aria-label={t("pick")}
          value={target?.id}
          placeholder={t("pick")}
          disabled={save.isPending}
          onChange={(key) => {
            notify("");
            select(key);
            setAdopt([]);
            save.reset();
          }}
          options={binding.versions.map((v) => ({
            value: v.id,
            label: [
              label(v),
              v.parent && t("parent", { number: v.parent }),
              t(v.own ? (v.evolved ? "evolved" : "own") : "external"),
              t(v.disabled ? "disabled" : v.shared ? "shared" : "private"),
              v.created.slice(0, 10),
            ]
              .filter(Boolean)
              .join(" · "),
          }))}
        />
      ) : (
        <span className="text-gray-500">{t("first")}</span>
      )}
      {target && (
        <>
          {preview.isFetching && <Spin />}
          {(preview.isError || save.isError) && (
            <Alert type="error" title={t("error")} />
          )}
          {target.disabled ? (
            <Alert type="error" title={t("disabled")} />
          ) : (
            preview.data && (
              <>
                <ResourceDifference preview={preview.data} />
                {binding.kind === "tool" && target.id !== binding.draft_id && (
                  <span className="text-sm text-gray-500">{t("hint")}</span>
                )}
                {Object.entries(preview.data.overrides).map(([key, value]) => (
                  <Checkbox
                    key={key}
                    checked={adopt.includes(key)}
                    onChange={(e) =>
                      setAdopt(
                        e.target.checked
                          ? [...adopt, key]
                          : adopt.filter((k) => k !== key)
                      )
                    }
                  >
                    {t("adopt", { key, value })}
                  </Checkbox>
                ))}
                {preview.data.issue && (
                  <Alert type="warning" title={t(preview.data.issue)} />
                )}
              </>
            )
          )}
          {!target.disabled &&
            (target.id !== binding.draft_id || !!adopt.length) && (
              <div>
                {control(
                  "apply",
                  !preview.data ||
                    !!preview.data.issue ||
                    preview.isError ||
                    preview.isFetching
                )}
              </div>
            )}
          {target.managed && (
            <details key={target.id} className="border-t pt-3">
              <summary className="cursor-pointer text-sm">
                {t("manage")}
              </summary>
              <Flex vertical gap={8} className="mt-2">
                <span className="text-sm text-gray-500">
                  {t("references", { count: target.references })}
                </span>
                <Flex gap={8} wrap>
                  {!target.disabled &&
                    control(target.shared ? "withdraw" : "share")}
                  {control(target.disabled ? "enable" : "disable")}
                </Flex>
              </Flex>
            </details>
          )}
        </>
      )}
    </Flex>
  );
}

function AgentSelector({ select }: { select: (value: number) => void }) {
  const { t } = useTranslation("common", { keyPrefix: "resourceVersions" });
  const { agents, isLoading } = useAgentList("");
  return (
    <Select
      aria-label={t("agent")}
      placeholder={t("agent")}
      loading={isLoading}
      showSearch={{ optionFilterProp: "label" }}
      onChange={select}
      options={agents
        .filter((item) => item.permission !== "READ_ONLY")
        .map((item) => ({
          label: item.display_name || item.name,
          value: Number(item.id),
        }))}
    />
  );
}

type VersionProps = {
  agent?: number;
  liveVersion?: number;
  kind?: ResourceKind;
};

export function ResourceVersions(props: VersionProps) {
  const { t } = useTranslation("common", { keyPrefix: "resourceVersions" });
  const [open, setOpen] = useState(false);
  return (
    <>
      <Button
        size={props.agent ? "small" : "middle"}
        type={props.agent && props.kind ? "link" : "default"}
        onClick={() => setOpen(true)}
      >
        {t(props.kind || "title")}
      </Button>
      <ResourceVersionDrawer
        {...props}
        open={open}
        onClose={() => setOpen(false)}
      />
    </>
  );
}

export function ResourceVersionDrawer({
  agent: fixedAgent,
  kind,
  liveVersion,
  open,
  onClose,
}: VersionProps & { open: boolean; onClose: () => void }) {
  const { t } = useTranslation("common", { keyPrefix: "resourceVersions" });
  const [notice, notify] = useState("");
  const [selected, setSelected] = useState<number>();
  const agent = fixedAgent ?? selected;
  const list = useQuery({
    queryKey: ["resourceVersions", agent],
    queryFn: () => resourceRequest<{ items: ResourceBinding[] }>(agent!),
    enabled: open && !!agent,
    retry: false,
    gcTime: 0,
  });
  const rows = list.data?.items.filter((item) => !kind || item.kind === kind);
  return (
    <Drawer
      open={open}
      onClose={() => {
        onClose();
        notify("");
        setSelected(undefined);
      }}
      destroyOnHidden
      title={t(kind || "title")}
      extra={
        fixedAgent && liveVersion && kind ? (
          <VersionContents
            agentId={fixedAgent}
            version={liveVersion}
            tab={kind}
          />
        ) : null
      }
      size="min(740px, 100vw)"
    >
      <Flex vertical gap={16}>
        <div className="text-sm text-gray-500">{t("scope")}</div>
        {!fixedAgent && open && (
          <AgentSelector
            select={(value) => {
              notify("");
              setSelected(value);
            }}
          />
        )}
        {notice && (
          <Alert
            type="success"
            showIcon
            title={notice}
            closable
            onClose={() => notify("")}
          />
        )}
        {!agent ? null : list.isLoading ? (
          <Spin />
        ) : list.isError ? (
          <Alert type="error" title={t("error")} />
        ) : rows?.length ? (
          rows.map((row) => (
            <Picker
              key={[agent, row.kind, row.binding_id, row.revision].join(":")}
              agent={agent}
              binding={row}
              notify={notify}
            />
          ))
        ) : (
          <Empty description={t("empty")} />
        )}
      </Flex>
    </Drawer>
  );
}
