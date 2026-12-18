// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
import { useQuery } from "@tanstack/react-query";
import {
  Alert,
  Button,
  ConfigProvider,
  Descriptions,
  Drawer,
  Flex,
  Input,
  Spin,
  Table,
  theme,
} from "antd";
import type { TableColumnsType } from "antd";
import { useId, useState, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import {
  getTokenUsageUserDetail,
  getTokenUsageUsers,
} from "@/services/tokenUsageMonitoringService";
import type {
  NamedTokenUsageSelection,
  TokenUsageMetrics,
  TokenUsageUser,
} from "@/types/tokenUsageMonitoring";
import { MonitoringTokenCell } from "../shared/monitoringTableValues";
import styles from "../../agentMonitoring.module.css";

const fields = ["total_tokens", "input_tokens", "output_tokens"] as const;

export function TokenUsageUsersPanel({
  scope,
  hasTenant,
  loadingScope,
  viewer,
  groupSelect,
}: {
  scope: NamedTokenUsageSelection | null;
  hasTenant: boolean;
  loadingScope: boolean;
  viewer: { id: string; tenant: string };
  groupSelect: ReactNode;
}) {
  const { t, i18n } = useTranslation("common");
  const {
    token: { controlHeight },
  } = theme.useToken();
  const title = useId();
  const [input, setInput] = useState("");
  const [filter, setFilter] = useState({ search: "", page: 1, pageSize: 20 });
  const [selected, setSelected] = useState<string>();
  const queryKey = ["namedTokenUsage", viewer.id, viewer.tenant, scope];
  const users = useQuery({
    queryKey: [...queryKey, "users", filter],
    queryFn: ({ signal }) => getTokenUsageUsers(scope!, filter, signal),
    enabled: Boolean(scope),
  });
  const detail = useQuery({
    queryKey: [...queryKey, "user", selected],
    queryFn: ({ signal }) => getTokenUsageUserDetail(scope!, selected!, signal),
    enabled: Boolean(scope && selected),
  });
  const data = detail.data?.data;
  const number = new Intl.NumberFormat(i18n.language);
  const percent = new Intl.NumberFormat(i18n.language, {
    style: "percent",
    maximumFractionDigits: 2,
  });
  const token = (value: string | null) =>
    value === null ? (
      "—"
    ) : (
      <MonitoringTokenCell
        value={value}
        language={i18n.language}
        className={styles.tokenCardValue}
      />
    );
  const count = (value: number | null) =>
    value === null ? "—" : number.format(value);
  const coverage = (values: TokenUsageMetrics) =>
    values.reporting_coverage === null
      ? "—"
      : t("ops.monitoring.tokenUsage.coverageDetail", {
          reported: number.format(values.reported_request_count),
          eligible: number.format(values.eligible_request_count),
          rate: percent.format(values.reporting_coverage),
        });
  const metrics = [
    ...fields.map((field) => ({
      title: t(`ops.monitoring.tokenUsage.${field}`),
      dataIndex: field,
      width: 132,
      ellipsis: true,
      align: "right" as const,
      render: token,
    })),
    {
      title: t("ops.monitoring.tokenUsage.requests"),
      dataIndex: "request_count",
      width: 176,
      ellipsis: true,
      align: "right" as const,
      render: count,
    },
  ] satisfies TableColumnsType<TokenUsageMetrics>;
  const searchLabel = t("tenantResources.users.searchUsernameOrEmail");

  return (
    <section
      className={styles.trend}
      aria-labelledby={title}
      aria-busy={loadingScope || users.isFetching}
    >
      <header className={styles.trendHeader}>
        <h3 id={title}>{t("ops.monitoring.tokenUsage.title")}</h3>
      </header>
      <Flex vertical gap={12}>
        {hasTenant && (
          <Flex gap={8} wrap>
            {groupSelect}
            <ConfigProvider
              theme={{ components: { Input: { controlHeight } } }}
            >
              <Input.Search
                aria-label={searchLabel}
                placeholder={searchLabel}
                value={input}
                maxLength={255}
                allowClear
                onChange={(event) => setInput(event.target.value)}
                onSearch={(search) =>
                  setFilter((previous) => ({
                    ...previous,
                    search: search.trim(),
                    page: 1,
                  }))
                }
                style={{ width: 240 }}
              />
            </ConfigProvider>
          </Flex>
        )}
        {loadingScope ? (
          <Spin aria-label={t("common.loading")} />
        ) : !hasTenant ? (
          <p className={styles.publication}>
            {t("ops.monitoring.tokenUsage.tenantRequired")}
          </p>
        ) : !scope ? (
          <p className={styles.publication}>
            {t("ops.monitoring.chooseRange")}
          </p>
        ) : users.isError ? (
          <Alert
            type="error"
            showIcon
            title={t("ops.loadError")}
            action={
              <Button onClick={() => void users.refetch()}>
                {t("common.refresh")}
              </Button>
            }
          />
        ) : (
          <Table<TokenUsageUser>
            tableLayout="fixed"
            size="small"
            rowKey="user_id"
            loading={users.isFetching}
            dataSource={users.data?.data.items}
            scroll={{ x: 812 }}
            pagination={{
              current: filter.page,
              pageSize: filter.pageSize,
              total: users.data?.data.total ?? 0,
              showSizeChanger: true,
              onChange: (page, pageSize) =>
                setFilter((previous) => ({
                  ...previous,
                  page: previous.pageSize === pageSize ? page : 1,
                  pageSize,
                })),
            }}
            columns={[
              {
                title: t("ops.monitoring.tokenUsage.username"),
                dataIndex: "username",
                width: 240,
                render: (name: string, row) => (
                  <>
                    <Button
                      type="link"
                      className={styles.tableNameLink}
                      title={name}
                      onClick={() => setSelected(row.user_id)}
                    >
                      <span className={styles.displayName}>{name}</span>
                    </Button>
                    {row.reported_request_count <
                      row.eligible_request_count && (
                      <small className={styles.rowTenant}>
                        {t("ops.monitoring.tokenUsage.partialReporting")}
                      </small>
                    )}
                  </>
                ),
              },
              ...metrics,
            ]}
          />
        )}
      </Flex>
      <Drawer
        open={Boolean(selected)}
        onClose={() => setSelected(undefined)}
        title={data?.username ?? t("ops.monitoring.tokenUsage.userDetail")}
        size="large"
        mask={false}
        focusable={{ trap: false }}
      >
        {!scope ? (
          <p className={styles.publication}>
            {t("ops.monitoring.chooseRange")}
          </p>
        ) : detail.isError ? (
          <Alert
            type="error"
            showIcon
            title={t("ops.loadError")}
            action={
              <Button onClick={() => void detail.refetch()}>
                {t("common.refresh")}
              </Button>
            }
          />
        ) : data ? (
          <Flex vertical gap={16}>
            <Descriptions size="small" column={2}>
              {fields.map((field) => (
                <Descriptions.Item
                  key={field}
                  label={t(`ops.monitoring.tokenUsage.${field}`)}
                >
                  {token(data.total[field])}
                </Descriptions.Item>
              ))}
              <Descriptions.Item
                label={t("ops.monitoring.tokenUsage.requests")}
              >
                {count(data.total.request_count)}
              </Descriptions.Item>
              <Descriptions.Item
                label={t("ops.monitoring.tokenUsage.coverage")}
              >
                {coverage(data.total)}
              </Descriptions.Item>
            </Descriptions>
            <Table<TokenUsageMetrics & { statistic_date: string }>
              size="small"
              rowKey="statistic_date"
              dataSource={data.daily}
              scroll={{ x: "max-content" }}
              pagination={{ defaultPageSize: 10, showSizeChanger: false }}
              columns={[
                {
                  title: t("ops.monitoring.date"),
                  dataIndex: "statistic_date",
                },
                ...metrics,
                {
                  title: t("ops.monitoring.tokenUsage.coverage"),
                  key: "reporting_coverage",
                  align: "right",
                  render: (_, day) => coverage(day),
                },
              ]}
            />
          </Flex>
        ) : (
          <Spin />
        )}
      </Drawer>
    </section>
  );
}
