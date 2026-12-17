# Runtime 按需执行记忆预检索方案

**状态**　设计方案，尚未实施。适用于 Agent 对话启动前的自动记忆检索。

## 目标与依据

如果当前租户、用户和 Agent 范围内没有可用的本地短期记忆，跳过问题向量生成（Embedding）和 Elasticsearch（ES）向量检索。长期记忆注入、外部记忆检索和记忆写入能力保持原有行为。

目前，开启自动记忆且问题非空时，Runtime 会在启动 Agent 前生成问题向量并查询 ES，随后才通过数据库校验候选记忆。即使数据库里没有符合条件的记录，也会产生模型调用和网络开销。

上轮隔离诊断中，负载从每秒 1 次提高到目标每秒 1.82 次时，记忆预检索耗时中位数从 0.30 秒升至 2.40 秒。随后对测试账号做只读统计，12 个测试 Agent 中有 11 个没有有效短期记忆，另外 1 个有 1 条。该分布仅代表查询时的测试环境。

## 改造流程

1. 保留现有作用域校验和自动记忆开关。未通过校验或未开启自动记忆时，沿用现有返回逻辑。
2. 读取长期记忆和检索配置时，同时查询当前范围内是否有有效的本地短期记忆，返回 `has_active_short_term_memory`。
3. 根据该字段选择本地检索路径。外部检索仍按原条件独立执行，两个分支继续并行。
4. 合并可用结果，沿用现有排序、命中记录、提示词组装和记忆工具配置逻辑，再启动 Agent。

```text
读取并校验记忆配置，取得长期记忆和短期记忆存在标志
    ├─ 本地检索
    │   ├─ 无有效短期记忆 → 返回空列表
    │   └─ 有有效短期记忆 → Embedding → ES 检索 → 数据库校验
    └─ 外部检索 → 按原配置执行
                 ↓
合并检索结果，注入长期记忆和命中内容 → 启动 Agent
```

## 代码改动

### 1. 在读取配置时判断是否存在有效短期记忆

修改 [infrastructure/rdb/memory_prompt.py](../infrastructure/rdb/memory_prompt.py) 中的 `PromptMemorySettings` 和 `read_prompt_memory_settings()`。使用 SQLAlchemy 将下列 `EXISTS` 表达式合并到现有配置查询中，避免新增数据库往返。配置项缺失时也要返回存在标志，可将配置值和存在判断分别作为标量子查询放入同一条 `SELECT`。

```sql
SELECT EXISTS (
    SELECT 1
    FROM nexent.memory_records_t
    WHERE tenant_id = :tenant_id
      AND user_id = :user_id
      AND agent_id = :agent_id
      AND layer = 'agent'
      AND memory_type = 'short_term'
      AND status = 'active'
      AND delete_flag = 'N'
) AS has_active_short_term_memory;
```

- 参数来自已校验的调用身份和当前 Agent。将 `agent_id` 转为字符串，与存储字段类型一致。
- 过滤条件与 `read_prompt_memory_hits()` 保持一致。Agent 短期记忆跨会话共享，不能按当前 `conversation_id` 过滤。
- 优先使用现有 `idx_memory_records_agent` 索引的前三列，实施时用代表性数据核对执行计划。首版无需变更表结构。

### 2. 只跳过本地向量检索分支

修改 [backend/runtime/agentos/memory_preparation.py](../backend/runtime/agentos/memory_preparation.py) 中的 `prepare_prompt_memory()`。保留 `asyncio.gather()` 的并行结构，仅调整本地分支。示意代码如下。

```python
local_search = (
    _vector_search(request, actor, deadline)
    if settings.has_active_short_term_memory
    else asyncio.sleep(0, result=[])
)
local, external = await asyncio.gather(local_search, external_search)
```

其中 `external_search` 表示现有外部检索协程。明确无记录时返回 `[]`，保留 `None` 表示检索不可用的语义。不得提前返回整个 `prepare_prompt_memory()`，否则会跳过外部检索和长期记忆组装。

## 一致性与异常处理

| 场景 | 预期行为 |
|---|---|
| 仅有长期记忆 | 保留租户和用户长期记忆，跳过本地向量检索 |
| 仅有外部记忆 | 外部检索正常执行，命中内容仍可注入 |
| 只有已删除、已归档或已禁用的记录 | 视为没有有效短期记忆 |
| 其他租户、用户或 Agent 有记忆 | 不影响当前范围的判断，不允许跨范围读取 |
| 主 Agent 和子 Agent 的记忆分布不同 | 每个 Agent 独立判断，不沿用父级结果 |
| 判断后新增记忆 | 本轮可能看不到并发写入，下次对话重新查询，不缓存空结果 |
| 判断后记忆被删除或禁用 | 保留检索后的数据库校验，剔除失效命中 |
| 配置读取异常或超时 | 沿用现有错误处理和降级逻辑，单独统计失败，避免计入正常跳过 |

本次不改变检索超时、模型重试策略、对外接口或记忆写入逻辑。

## 预期收益

假设 12 个 Agent 各接收 15 次独立对话，记忆分布保持不变，所有请求均开启自动记忆、问题非空且不含子 Agent。按每次原本执行一次本地检索估算如下。

| 指标 | 原路径 | 按需检索后预计 |
|---|---:|---:|
| 对话请求 | 180 | 180 |
| 用于本地预检索的 Embedding 调用 | 180 | 15 |
| 本地 ES 向量检索 | 180 | 15 |

两类调用各预计减少 165 次，降幅约 **91.7%**。这是调用次数估算，实际启动时间和端到端延迟需要重新压测。有效短期记忆覆盖率越高，可跳过的请求越少。

## 验收与回退

1. **功能回归**　覆盖上述场景。无记录时断言本地 Embedding 和 ES 调用次数均为 0。有记录时对比改造前后的授权命中、长期记忆和外部记忆内容。验证首次写入成功后，下一次对话能检索到该记录。
2. **数据库验证**　对比配置读取的 SQL 数量和耗时，确认未增加往返。对空记录和大量记录两种数据分布分别检查执行计划。
3. **性能对照**　在相同三副本、每副本 2 核 2 GiB 环境下，使用相同问题和 Agent 分布，每秒 3 次持续 60 秒。分别测试原始记忆分布和全部 Agent 均有记忆两种情况，记录正常跳过数、检索失败数、Embedding 与 ES 调用数、启动等待及完整响应的 P50 和 P95。
4. **回退**　若出现记忆漏召回或性能回退，恢复原有本地检索分支和配置查询。方案无需迁移或回滚记忆数据。
