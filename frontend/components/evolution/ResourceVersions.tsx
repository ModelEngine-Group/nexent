// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import dayjs from "dayjs";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import {
  Alert,
  Button,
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
} from "@/services/resourceVersionService";

function fieldText(value: ResourceFields[string]) {
  return typeof value === "string"
    ? value
    : Object.entries(value || {})
        .map(([key, v]) => key + " · " + v)
        .join("\n");
}

export function ResourceDifference({ preview }: { preview: Preview }) {
  const { t } = useTranslation("common", { keyPrefix: "resourceVersions" });
  const fields = Object.keys(preview.after)
    .filter((key) => key !== "presets")
    .filter(
      (key) => fieldText(preview.before[key]) !== fieldText(preview.after[key])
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
              {fieldText(preview.before[key]) || "—"}
            </div>
            <div className="min-w-0 bg-green-50 p-3">
              {fieldText(preview.after[key]) || "—"}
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
  const [id, select] = useState<number | undefined>(
    binding.draft_id ?? undefined
  );
  const version = (key: number | null | undefined) =>
    binding.versions.find((v) => v.id === key);
  const label = (v?: Release) => (v ? "v" + v.number : t("legacy"));
  const target = version(id);
  const latest = binding.versions.find((v) => !v.disabled);
  const preview = useQuery({
    queryKey: [
      "resourcePreview",
      agent,
      binding.kind,
      binding.binding_id,
      binding.revision,
      id,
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
    mutationFn: () =>
      resourceRequest(agent, {
        action: "apply",
        binding,
        version: target!,
        token: preview.data?.token,
      }),
    onSuccess: () => {
      notify(t("saved"));
      void client.invalidateQueries({ queryKey: ["resourceVersions", agent] });
      void client.invalidateQueries({
        queryKey: ["agentVersionDetail", agent, 0],
      });
    },
  });
  const hasChoices = binding.versions.length > 1 || !binding.draft_id;
  const cannotApply =
    save.isPending ||
    !preview.data ||
    !!preview.data.issue ||
    preview.isError ||
    preview.isFetching;
  return (
    <Flex vertical gap={12} className="rounded-lg border p-4">
      <Flex align="center" wrap gap={8}>
        {binding.kind === "tool" && <strong>{t("tool")}</strong>}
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
        {binding.kind === "skill" &&
          latest &&
          latest.number > (version(binding.draft_id)?.number ?? 0) && (
            <Tag color="blue">
              {t("latest")} v{latest.number}
            </Tag>
          )}
      </Flex>
      {hasChoices &&
        (binding.versions.length ? (
          <Select
            aria-label={t("pick")}
            value={target?.id}
            placeholder={t("pick")}
            disabled={save.isPending}
            onChange={(key) => {
              notify("");
              select(key);
              save.reset();
            }}
            options={binding.versions.map((v) => ({
              value: v.id,
              label: [
                label(v),
                v.parent && t("parent", { number: v.parent }),
                t(
                  v.manual
                    ? "manual"
                    : v.own
                      ? v.evolved
                        ? "evolved"
                        : "own"
                      : "external"
                ),
                v.disabled && t("disabled"),
                dayjs(v.created).format("YYYY-MM-DD"),
              ]
                .filter(Boolean)
                .join(" · "),
            }))}
          />
        ) : (
          <span className="text-gray-500">{t("first")}</span>
        ))}
      {target && (
        <>
          {preview.isFetching && !target.disabled && <Spin />}
          {(preview.isError || save.isError) && (
            <Alert type="error" title={t("error")} />
          )}
          {target.disabled ? (
            <Alert type="error" title={t("disabled")} />
          ) : (
            preview.data && (
              <>
                {target.id === binding.draft_id ? (
                  <div className="divide-y">
                    {Object.entries(preview.data.before).map(
                      ([key, value]) =>
                        key !== "presets" &&
                        fieldText(value) && (
                          <div key={key} className="py-2">
                            <strong>{t(key)}</strong>
                            <div className="mt-1 whitespace-pre-wrap break-words">
                              {fieldText(value)}
                            </div>
                          </div>
                        )
                    )}
                  </div>
                ) : (
                  <ResourceDifference preview={preview.data} />
                )}
                {binding.kind === "tool" && target.id !== binding.draft_id && (
                  <span className="text-sm text-gray-500">{t("hint")}</span>
                )}
                {preview.data.issue && (
                  <Alert type="warning" title={t(preview.data.issue)} />
                )}
              </>
            )
          )}
          {!target.disabled && target.id !== binding.draft_id && (
            <div>
              <Popconfirm
                title={t("applyConfirm")}
                onConfirm={() => save.mutate()}
                disabled={cannotApply}
              >
                <Button type="primary" disabled={cannotApply}>
                  {t("apply")}
                </Button>
              </Popconfirm>
            </div>
          )}
        </>
      )}
    </Flex>
  );
}

type VersionProps = {
  agent: number;
  resourceId: number;
  name: string;
  kind: ResourceKind;
};

export function ResourceVersions(props: VersionProps) {
  const { t } = useTranslation("common", { keyPrefix: "resourceVersions" });
  const [open, setOpen] = useState(false);
  const title = [t(props.kind), props.name].join(" · ");
  return (
    <>
      <Button
        size="small"
        type="link"
        aria-label={title}
        onClick={() => setOpen(true)}
      >
        {t("entry")}
      </Button>
      <Drawer
        open={open}
        onClose={() => setOpen(false)}
        destroyOnHidden
        title={title}
        size="min(740px, 100vw)"
      >
        {open && <BindingVersions {...props} />}
      </Drawer>
    </>
  );
}

export function BindingVersions({ agent, kind, resourceId }: VersionProps) {
  const { t } = useTranslation("common", { keyPrefix: "resourceVersions" });
  const [notice, notify] = useState("");
  const list = useQuery({
    queryKey: ["resourceVersions", agent],
    queryFn: () => resourceRequest<{ items: ResourceBinding[] }>(agent),
    retry: false,
    gcTime: 0,
  });
  const rows = list.data?.items.filter(
    (item) => item.kind === kind && item.resource_id === resourceId
  );
  return (
    <Flex vertical gap={12}>
      {notice && (
        <Alert
          type="success"
          showIcon
          title={notice}
          closable
          onClose={() => notify("")}
        />
      )}
      {list.isLoading ? (
        <Spin />
      ) : list.isError ? (
        <Alert type="error" title={t("error")} />
      ) : rows?.length ? (
        <>
          {rows.map((row) => (
            <Picker
              key={[agent, row.kind, row.binding_id, row.revision].join(":")}
              agent={agent}
              binding={row}
              notify={notify}
            />
          ))}
          {rows.some((row) =>
            row.versions.some((v) => v.id !== row.draft_id)
          ) && <div className="text-sm text-gray-500">{t("scope")}</div>}
        </>
      ) : (
        <Empty description={t("empty")} />
      )}
    </Flex>
  );
}
