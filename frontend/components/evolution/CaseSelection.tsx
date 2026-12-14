// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { useMemo, useState } from "react";
import {
  Alert,
  Button,
  Flex,
  Input,
  Modal,
  Radio,
  Table,
  Tag,
  Typography,
} from "antd";
import { useEvolutionText } from "@/hooks/evolution/useEvolution";
import type { EvaluationSetCase } from "@/types/agentEvaluation";
import type { StartValues } from "@/types/evolution";
import { useSetCases } from "./Inputs";

interface Props {
  value: StartValues;
  change: (patch: StartValues) => void;
}

function CasePicker({
  value,
  mode,
  onConfirm,
  onClose,
}: {
  value: StartValues;
  mode: "focus" | "range";
  onConfirm: (ids: number[]) => void;
  onClose: () => void;
}) {
  const e = useEvolutionText();
  const cases = useSetCases(value.evaluation_set_id);
  const focus = mode === "focus";
  const priority = value.focus_case_ids ?? [];
  const locked = focus ? [] : priority;
  const [selection, setSelection] = useState<number[]>(
    focus ? priority : (value.case_ids ?? [])
  );
  const [query, setQuery] = useState("");
  const rows = useMemo(() => {
    const keyword = query.trim().toLowerCase();
    return (cases.data ?? []).filter(
      (row) =>
        !keyword ||
        [
          "#" + row.evaluation_set_case_id,
          row.case_id,
          row.inputs.query,
          row.label?.answer,
        ].some((text) => text?.toLowerCase().includes(keyword))
    );
  }, [cases.data, query]);
  const update = (ids: number[]) =>
    setSelection([...new Set([...locked, ...ids])]);
  return (
    <Modal
      open
      centered
      width={760}
      title={e(focus ? "pickFocusTitle" : "selectRange")}
      onCancel={onClose}
      onOk={() => onConfirm(selection)}
      okText={e("confirmCases")}
      cancelText={e("cancel")}
      okButtonProps={{
        disabled:
          cases.isLoading || cases.isError || (!focus && !selection.length),
      }}
    >
      <Flex vertical gap={12}>
        <Typography.Text type="secondary">
          {e(focus ? "focusHint" : "subsetHint")}
        </Typography.Text>
        {focus && value.source_evaluation_id && (
          <Typography.Text type="secondary">
            {e("focusFromReport")}
          </Typography.Text>
        )}
        <Flex align="center" gap={12} wrap>
          <Input
            className="min-w-0 flex-1"
            allowClear
            aria-label={e("caseSearch")}
            placeholder={e("caseSearchHint")}
            value={query}
            onChange={(event) => setQuery(event.target.value)}
          />
          <span>{e("selectedCount", { count: selection.length })}</span>
          <Button
            type="link"
            size="small"
            disabled={!rows.length}
            onClick={() =>
              update([
                ...selection,
                ...rows.map((row) => row.evaluation_set_case_id),
              ])
            }
          >
            {e("selectAll")}
          </Button>
          <Button
            type="link"
            size="small"
            disabled={selection.length <= locked.length}
            onClick={() => update([])}
          >
            {e("clear")}
          </Button>
        </Flex>
        {cases.isError ? (
          <Alert
            type="error"
            title={e("failed")}
            action={
              <Button onClick={() => cases.refetch()}>{e("load")}</Button>
            }
          />
        ) : (
          <Table<EvaluationSetCase>
            rowKey="evaluation_set_case_id"
            dataSource={rows}
            loading={cases.isFetching}
            size="small"
            pagination={{
              pageSize: 8,
              showSizeChanger: false,
              hideOnSinglePage: true,
            }}
            scroll={{ y: "36vh" }}
            rowSelection={{
              selectedRowKeys: selection,
              preserveSelectedRowKeys: true,
              hideSelectAll: true,
              getCheckboxProps: (row) => ({
                disabled: locked.includes(row.evaluation_set_case_id),
                "aria-label": e("caseNo") + " #" + row.evaluation_set_case_id,
              }),
              onChange: (keys) => update(keys.map(Number)),
            }}
            columns={[
              {
                title: e("caseNo"),
                width: 128,
                render: (_, row) => (
                  <Flex vertical gap={4} align="start" className="break-all">
                    <span>#{row.evaluation_set_case_id}</span>
                    {row.case_id && (
                      <Typography.Text type="secondary">
                        {row.case_id}
                      </Typography.Text>
                    )}
                    {locked.includes(row.evaluation_set_case_id) && (
                      <Tag color="processing">{e("caseFocusTag")}</Tag>
                    )}
                    {!!row.session_id && !!row.turn_order && (
                      <Tag>{e("caseTurn", { turn: row.turn_order })}</Tag>
                    )}
                  </Flex>
                ),
              },
              {
                title: e("questionPreview"),
                render: (_, row) => <CaseText text={row.inputs.query} />,
              },
              {
                title: e("expected"),
                render: (_, row) => <CaseText text={row.label?.answer} />,
              },
            ]}
          />
        )}
      </Flex>
    </Modal>
  );
}

function CaseText({ text }: { text?: string }) {
  return (
    <Typography.Paragraph
      className="!mb-0 whitespace-pre-wrap break-words"
      ellipsis={{ rows: 2, expandable: "collapsible" }}
    >
      {text || "—"}
    </Typography.Paragraph>
  );
}

export function FocusInput({ value, change }: Props) {
  const e = useEvolutionText();
  const [open, setOpen] = useState(false);
  const count = value.focus_case_ids?.length ?? 0;
  return (
    <Flex vertical gap={6} className="min-w-0 flex-1">
      <span>{e("focusLabel")}</span>
      <Flex align="center" gap={8} wrap>
        <Button
          disabled={!value.evaluation_set_id}
          onClick={() => setOpen(true)}
        >
          {e("selectFocus")}
        </Button>
        <Typography.Text type="secondary">
          {count ? e("focus", { count }) : e("focusAuto")}
        </Typography.Text>
        {!!count && (
          <Button
            type="link"
            size="small"
            onClick={() => change({ focus_case_ids: [] })}
          >
            {e("clearFocus")}
          </Button>
        )}
      </Flex>
      {open && (
        <CasePicker
          mode="focus"
          value={value}
          onClose={() => setOpen(false)}
          onConfirm={(ids) => {
            change({
              focus_case_ids: ids,
              case_ids: value.case_ids
                ? [...new Set([...value.case_ids, ...ids])]
                : undefined,
            });
            setOpen(false);
          }}
        />
      )}
    </Flex>
  );
}

export function CoverageInput({ value, change }: Props) {
  const e = useEvolutionText();
  const [open, setOpen] = useState(false);
  const partial = !!value.case_ids;
  return (
    <Flex vertical gap={8}>
      <Flex align="center" gap={12} wrap>
        <span>{e("rangeLabel")}</span>
        <Radio.Group
          aria-label={e("rangeLabel")}
          value={partial}
          options={[
            { label: e("allCases"), value: false },
            { label: e("subset"), value: true },
          ]}
          onChange={(event) =>
            change({
              case_ids: event.target.value
                ? (value.focus_case_ids ?? [])
                : undefined,
            })
          }
        />
        {partial && (
          <>
            <Button
              disabled={!value.evaluation_set_id}
              onClick={() => setOpen(true)}
            >
              {e("selectRange")}
            </Button>
            <span>{e("selectedCount", { count: value.case_ids?.length })}</span>
          </>
        )}
      </Flex>
      <Typography.Text type="secondary">
        {e(partial ? "subsetHint" : "rangeHint")}
      </Typography.Text>
      {open && (
        <CasePicker
          mode="range"
          value={value}
          onClose={() => setOpen(false)}
          onConfirm={(ids) => {
            change({ case_ids: ids });
            setOpen(false);
          }}
        />
      )}
    </Flex>
  );
}
