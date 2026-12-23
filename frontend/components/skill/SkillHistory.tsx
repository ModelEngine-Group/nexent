// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { useEffect, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import {
  Alert,
  Button,
  Drawer,
  Flex,
  Popconfirm,
  Select,
  Spin,
  Tag,
} from "antd";
import { useTranslation } from "react-i18next";
import {
  skillHistory,
  type SkillRelease,
  type SkillPackage,
} from "@/services/resourceVersionService";

function usePackage(id: number, version?: number) {
  return useQuery({
    queryKey: ["skill-package", id, version],
    queryFn: () => skillHistory(id, version!),
    enabled: Boolean(version),
    gcTime: 0,
    retry: false,
  });
}

export default function SkillHistory({
  id,
  base,
  onCatalog,
  onEdit,
}: {
  id: number;
  base?: SkillRelease;
  onCatalog?: (id?: number) => void;
  onEdit?: (version: SkillRelease, data: SkillPackage) => void;
}) {
  const { t } = useTranslation("common", { keyPrefix: "resourceVersions" });
  const [open, setOpen] = useState(false);
  const [selected, setSelected] = useState<number>();
  const [other, setOther] = useState<number>();
  const list = useQuery({
    queryKey: ["skill-history", id],
    queryFn: () => skillHistory(id),
    refetchOnWindowFocus: false,
    retry: false,
    gcTime: 0,
  });
  const rows = list.data ?? [];
  const current = rows.find((v) => v.catalog);
  useEffect(() => {
    onCatalog?.(current?.id);
  }, [current?.id, onCatalog]);
  const right = rows.find((v) => v.id === selected) ?? rows[0];
  const left =
    rows.find((v) => v.id === other) ??
    (right !== current ? (current ?? rows[1]) : rows.find((v) => v !== right));
  const before = usePackage(id, open ? left?.id : undefined);
  const after = usePackage(id, open ? right?.id : undefined);
  if (list.isError)
    return onCatalog ? <Alert type="warning" title={t("loadFailed")} /> : null;
  if (!right) return null;
  const options = rows.map((v) => ({
    value: v.id,
    label: [
      "v" + v.number,
      t(v.origin),
      v.parent ? t("parent", { number: v.parent }) : null,
      new Date(v.created).toLocaleString(),
    ]
      .filter(Boolean)
      .join(" · "),
  }));
  const cols = left ? [before.data, after.data] : [after.data];
  const paths = Array.from(
    new Set(cols.flatMap((col) => col?.files.map((f) => f.path) ?? []))
  );
  return (
    <Flex align="center" gap="small" wrap className="mb-3 shrink-0">
      {current && (
        <Tag>
          {t("catalog")} v{current.number}
        </Tag>
      )}
      {rows[0] !== current && (
        <Tag color="blue">
          {t("latest")} v{rows[0].number}
        </Tag>
      )}
      {base && (
        <Tag color="blue">
          {t("editingFrom")} v{base.number}
        </Tag>
      )}
      <Button size="small" type="link" onClick={() => setOpen(true)}>
        {t("history")}
      </Button>
      <Drawer
        open={open}
        onClose={() => setOpen(false)}
        title={t("history")}
        size="min(960px, 96vw)"
        footer={
          onEdit &&
          after.data && (
            <Flex justify="end">
              <Popconfirm
                title={t("replace")}
                onConfirm={() => {
                  onEdit(right, after.data!);
                  setOpen(false);
                }}
              >
                <Button type="primary">
                  {t("editFrom")} v{right.number}
                </Button>
              </Popconfirm>
            </Flex>
          )
        }
      >
        <div
          className={left ? "grid grid-cols-1 gap-3 sm:grid-cols-2" : "grid"}
        >
          {left && (
            <Select
              aria-label={t("compareWith")}
              value={left.id}
              options={options}
              onChange={setOther}
            />
          )}
          <Select
            aria-label={t("pick")}
            value={right.id}
            options={options}
            onChange={setSelected}
          />
        </div>
        {after.isError || before.isError ? (
          <Alert type="error" title={t("loadFailed")} />
        ) : cols.some((col) => !col) ? (
          <Spin className="mt-4" />
        ) : (
          [t("description"), t("body"), ...paths].map((label, i) => {
            const values = cols.map((col) =>
              i === 0
                ? col?.description
                : i === 1
                  ? col?.content
                  : col?.files.find((f) => f.path === label)?.content
            );
            const changed =
              left &&
              (values[0] !== values[1] ||
                (i > 1 && left.files[label] !== right.files[label]));
            return (
              <section key={i} className="mt-4">
                <strong>{label}</strong>
                <div
                  className={
                    left
                      ? "mt-2 grid grid-cols-1 overflow-hidden rounded-lg border sm:grid-cols-2"
                      : "mt-2 rounded-lg border"
                  }
                >
                  {values.map((value, col) => (
                    <div
                      key={col}
                      className={
                        "min-w-0 whitespace-pre-wrap break-words p-3 " +
                        (changed ? (col ? "bg-green-50" : "bg-red-50") : "")
                      }
                    >
                      <Tag>v{(left && !col ? left : right).number}</Tag>
                      <div className="mt-2">
                        {value ||
                          (i > 1
                            ? (left && !col ? left : right).files[label]?.slice(
                                0,
                                12
                              )
                            : null) ||
                          "—"}
                      </div>
                    </div>
                  ))}
                </div>
              </section>
            );
          })
        )}
      </Drawer>
    </Flex>
  );
}
