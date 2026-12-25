# 轨迹统一查询与外部索引

## 通过一个客户端查询三层

[TrajectoryQueries](../../backend/contracts/system/trajectory_queries.py) 提供 `query(request)`。在 Nexent 后端 Python 环境中，把已认证的 `httpx.Client` 交给 [gateway_queries](gateway.py)。`base_url` 使用 Gateway 站点根地址，例如 `https://nexent.example.org`。客户端保留原会话，连接由调用方关闭。

```python
from contracts.system.trajectory_queries import DiagnosisHistoryQuery, RecordsQuery, StepSearchQuery
from infrastructure.trajectory_index.gateway import gateway_queries


def inspect_history(client):
    reader = gateway_queries(client)
    runs = reader.query(RecordsQuery(agent_id="42", status=["success", "error"], page=1, page_size=20))
    tools = dict(
        agent_id="42", agent_version_no=7, tool_name="lookup", behavior="failed",
        started_from="2026-12-01T00:00:00Z", started_to="2026-12-08T00:00:00Z",
    )
    steps = reader.query(StepSearchQuery(**tools))
    reports = reader.query(DiagnosisHistoryQuery(keyword="报销", source="execution", offset=0, limit=10))
    return runs, steps, reports
```

| 查询 | 如何继续读取 |
| --- | --- |
| 运行列表 | 用 `page` 和 `page_size` 翻页。`view="conversation"` 按会话归并，`total` 与当前视图一致 |
| 运行筛选项 | 使用 `RecordsQuery(facet="models", search="...", limit=20)`，将返回的 `next_cursor` 作为下次的 `cursor` |
| 操作明细 | 如果有下一页，使用 `StepSearchQuery(**tools, cursor=steps["next_cursor"])`。每页保留同一快照，不能同时传入 `snapshot_id` 和 `cursor` |
| 问题分析 | 按 `offset` 和 `limit` 读取本人的历史报告。先核验来源，再匹配 `agent` 和 `keyword`。`total` 按报告计数 |

每次只查询指定的一层。三层不会自动共享查询条件或快照。运行列表的时间包含终点，步骤和历史的时间排除终点。Ops 要求管理员权限，个人历史沿用 Management 的身份和来源校验。HTTP 请求失败时保留 `httpx.HTTPStatusError`，无效响应抛出 `ValueError`。快照失效返回 409，应重新查询并复核来源。

服务内调用使用 `ops.services.trajectory.query.queries_for(service, actor)` 或 `management.services.evolution.diagnosis_history.queries_for(user, tenant)`，仅绑定当前服务负责的查询。身份由认证上下文提供。未绑定的请求抛出 `LookupError`，未知请求类型抛出 `TypeError`。

## 操作明细的外部索引

Ops 默认从 PostgreSQL 的 `trajectory_step_t` 检索操作明细。开启外部索引后，后台会同步已发布的工具步骤。查询先从外部取候选运行 ID，再由 PostgreSQL 补查尚未同步的运行，核对当前权限和原始步骤，计算总数并分页。运行概况和问题分析继续使用现有存储。

### 启用 Elasticsearch 8

1. 对 Nexent 业务库依次应用 [步骤表迁移](../../deploy/sql/migrations/v2.9.2_007_trajectory_step_search.sql) 和 [同步记录迁移](../../deploy/sql/migrations/v2.9.2_008_trajectory_step_replica.sql)。已经应用过的迁移可跳过。
2. 确认 Ops 已启用轨迹读取和步骤检索。将以下变量注入各个 Ops 实例，重启 Ops。沿用现有 ES 集群时只需设置前两项。

```dotenv
TRAJECTORY_STEP_SEARCH_ENABLED=true
TRAJECTORY_STEP_INDEX_BACKEND=elasticsearch
TRAJECTORY_STEP_INDEX_NAME=nexent-trajectory-steps-v1
TRAJECTORY_STEP_INDEX_URL=https://search.example.org:9200
```

独立地址的凭据通过密钥管理服务注入 `TRAJECTORY_STEP_INDEX_API_KEY`。配置独立地址后不会沿用共享密钥。地址留空时使用 `ELASTICSEARCH_HOST`，专用密钥留空时才沿用 `ELASTICSEARCH_API_KEY`。

每个部署使用独立的物理索引。名称以 `nexent-trajectory-steps-` 开头，后缀以小写字母或数字开头，可包含小写字母、数字、下划线和连字符。只授予该索引所需的元数据读取、创建、读写和刷新权限。后台按严格映射建索引，拒绝别名、数据流、不兼容映射和会改变文档的默认或最终处理管道。

3. 用原页面或 `POST /api/trajectory/steps/search` 查询已知的工具调用。核对结果和计数，再检查索引中的文档及业务库回执。仅凭页面有结果无法判断外部同步是否成功。

```sql
SELECT target_id, count(*) AS receipts,
       count(confirmed_at) AS confirmed,
       count(*) FILTER (WHERE confirmed_at IS NULL) AS unconfirmed
FROM nexent.trajectory_step_replica_t
GROUP BY target_id;
```

回执在首次领取任务时创建，尚未领取的历史运行不会出现在这个统计里。`trajectory.replica_unavailable`、`trajectory.replica_deferred` 和 `trajectory.search_local_fallback` 分别表示同步服务不可用、单次操作待重试和查询回退。

### 接入其他索引

在可信 Python 包中实现 [StepIndex](base.py)，参考 [ES 适配器](elasticsearch.py)。工厂接收 `IndexSettings(url, api_key, index_name)`，返回一个可被读线程和同步线程并发使用的实例。网络请求须有超时，日志不得包含凭据和业务数据。

在插件的 `pyproject.toml` 中注册工厂。例如，`acme_search.provider` 模块提供 `build` 函数。

```toml
[project.entry-points."nexent.trajectory_step_indexes"]
acme = "acme_search.provider:build"
```

将插件和依赖安装到 Ops 镜像的 Python 环境中，配置 `TRAJECTORY_STEP_INDEX_BACKEND=acme` 及专用地址、密钥和索引名，重启 Ops。插件名使用小写，避开 `postgresql` 和 `elasticsearch`。缺少插件、同名插件超过一个或接口不完整会导致初始化失败。调用方不能通过 HTTP 请求指定插件或模块路径。

| 方法 | 实现要求 |
| --- | --- |
| `generation(*, create=False)` | 返回稳定且能唯一标识目标物理索引的非空字符串。重建或切换目标后必须变化。只允许后台在 `create=True` 时创建索引。 |
| `upsert(key, documents)` | `StepKey` 包含租户、运行和修订。以这三项和 `step_id` 幂等写入。所有步骤持久化且可检索后才能返回。部分成功、超时或结果未知时抛出 `IndexUnavailable`。 |
| `search(tenant_id, filters, *, limit)` | 按租户和 `StepFilter` 查询，返回完整、去重的运行 UUID 字符串列表。超限、分片失败或无法保证完整时抛出 `IndexUnavailable`。不得截断、只取首页或用空列表表示故障。 |
| `delete(key)` | 仅删除指定租户、运行和修订的步骤。重复删除安全，确保其他修订不受影响。 |
| `close()` | 关闭进程共享的客户端并释放资源。 |

所有筛选条件必须在同一步骤上满足。智能体和工具精确匹配，版本 `None` 表示不限，`0` 表示草稿。时间按 UTC 微秒比较，包含起点，排除终点。`all` 不限行为。`rejected` 匹配拒绝，`failed` 要求已派发且状态为 `error` 或 `failed`，`recovered` 要求有恢复记录，`repeated` 要求已派发、目标相同且参数和结果明确未变。未知值不能当作未变。

外部服务只接收 [StepDocument](base.py) 声明的筛选字段和 `StepKey`。禁止发送问答正文、工具参数、工具结果、用户身份、反馈和原始轨迹。候选上限取 `TRAJECTORY_QUERY_MAX_CANDIDATES`，默认 10000。回退到 PostgreSQL 后仍受原查询预算限制。

### 重建、停用和退役

- 同步延迟或外部查询失败时，本地已发布步骤仍可检索。权限变化、过期及归档替换先在本地生效，后台按修订清理外部副本。
- 不要对正在使用的索引单独删文档、设置自动过期或原地恢复旧快照。同一物理索引内静默丢失的已确认文档可能造成漏查。遇到这类情况，改用新的独立索引名并重启 Ops，后台将从 PostgreSQL 自动补建。
- 只停用外部索引时，将 `TRAJECTORY_STEP_INDEX_BACKEND` 改回 `postgresql` 并重启 Ops。保留本地步骤检索和原有数据。关闭 `TRAJECTORY_STEP_SEARCH_ENABLED` 会同时停用步骤检索和副本同步。
- 切换或停用后，Ops 不再连接旧目标。先确认所有实例已切换，再按保留策略清理旧专用索引、撤销旧凭据。旧代次回执保留在业务库，运维人员核实目标已永久退役后可按 `target_id` 单独清理。
