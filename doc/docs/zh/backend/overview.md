# 后端架构概览

Nexent 的后端采用 FastAPI 和 Python 构建，为 AI 智能体服务提供强大且可扩展的 API 平台。

## 技术栈

- **框架**: FastAPI
- **语言**: Python 3.11+
- **数据库**: PostgreSQL + Redis + Elasticsearch（Elasticsearch 同时承担向量检索与记忆索引）
- **文件存储**: MinIO
- **任务队列**: Celery + Ray
- **AI框架**: smolagents（位于 `sdk/nexent/`，backend 通过 SDK 调用）
- **向量数据库**: Elasticsearch

## 目录结构

```
backend/
├── contracts/
├── ext_components/
├── gateway/
│   ├── exposure/
│   ├── proxy/
│   ├── security/
│   └── utils/
├── management/
│   ├── api/
│   ├── db/
│   ├── maintenance/        # offline_recovery.py
│   └── services/
│       ├── agent/nl2agent/
│       ├── evaluation/
│       ├── model/          # configs/model_catalog.json, migrate_model_outlets.py
│       └── ...
├── mcp/
├── agentos/
├── ops/
├── permission/
│   └── identity/
├── plugins/memory/
├── runtime/
└── tools/
    ├── langchain/
    └── mcp/

deploy/common/bootstrap/
├── account.py
└── import_env_system_config.py

infrastructure/
├── file_processing/assets/
├── model_catalog_loader.py
├── voice/assets/
└── ...

web/
├── client.py
├── logging.py
├── rotating_file_handler.py
└── server/
```

Management 的 `api/`、`services/` 和 `db/` 按业务域对应。开发时钟仅提供 API，北向接口复用各业务库。表结构基类和模型注册只放在数据库层。

## 架构职责

### **应用层 (apps)**
- API路由定义
- 请求参数验证
- 响应格式化
- 身份验证和授权

### **服务层 (services)**
- 核心业务逻辑实现
- 数据处理和转换
- 外部服务集成
- 业务规则执行

### **数据层 (database)**
- 数据库操作和ORM模型
- 数据访问接口
- 事务管理
- 数据一致性和完整性

### **代理层 (agents)**
- AI代理核心逻辑和执行
- 工具调用和集成
- 推理和决策制定
- 代理生命周期管理

### **工具层 (utils)**
- 通用工具函数
- 配置管理
- 日志和监控
- 线程和进程管理

## 核心服务

### 代理管理
- 代理创建和配置
- 执行生命周期管理
- 工具集成和调用
- 性能监控

### 对话管理
- 消息处理和存储
- 上下文管理
- 历史记录跟踪
- 多租户支持

### 知识库
- 文档处理和索引
- 向量搜索和检索
- 文档摘要与聚类总结

### 文件管理
- 多格式文件处理
- MinIO存储集成
- 批处理能力
- 元数据提取

### 模型集成
- 多模型提供商支持
- 健康监控和故障转移
- 负载均衡和缓存
- 性能优化

## 前后端交互流程

### 1. 用户请求流程
```
用户输入 → 前端验证 → API调用 → 后端路由 → 业务服务 → 数据访问 → 数据库
```

### 2. AI Agent执行流程
```
用户消息 → Agent创建 → 工具调用 → 模型推理 → 流式响应 → 结果保存
```

### 3. 知识库文件处理流程
```
文件上传 → 临时存储 → 数据处理 → 向量化 → 知识库存储 → 索引更新
```

### 4. 实时文件处理流程
```
文件上传 → 临时存储 → 数据处理 → Agent → 回答
```

### 5. 前后端交互流程图

```mermaid
sequenceDiagram
    autonumber
    participant U as 用户
    participant F as React 前端
    participant A as 应用层 apps
    participant S as 服务层 services
    participant G as 智能体层 agents 与 SDK
    participant D as 数据层 database

    U->>F: 发起操作或提问
    F->>A: 通过 Nginx 和 Gateway 发送浏览器 API 请求（/api）
    A->>A: 参数校验、鉴权与租户隔离
    A->>S: 调用业务逻辑
    S->>D: 读写业务数据
    D-->>S: 返回数据
    S->>G: 构建智能体上下文并执行
    G->>G: 工具调用与模型推理
    G-->>S: 流式输出结果
    S-->>A: 业务结果或流式通道
    A-->>F: HTTP 响应（对话为 SSE 流式）
    F-->>U: 渲染回答
```

## 部署架构

### 容器服务
- **nexent-config**: 编辑态/配置服务 (端口 5010)
- **nexent-runtime**: 运行态服务 (端口 5014)
- **nexent-mcp**: MCP 服务 (SSE 端口 5011，管理 API 端口 5015)
- **nexent-northbound**: 北向开放 API 服务 (端口 5013)
- **nexent-postgresql**: 数据库 (端口 5434)
- **nexent-elasticsearch**: 搜索引擎 (端口 9210)
- **nexent-minio**: 对象存储 (端口 9010)
- **nexent-redis**: 缓存服务 (端口 6379)

### 可选服务
- **nexent-openssh-server**: 终端工具的SSH服务器 (端口 2222)

## 开发设置

### 环境搭建
```bash
cd backend
uv sync --extra data-process --extra test
```

### 服务启动

在仓库根目录执行以下命令。
```bash
export PYTHONPATH="$PWD/backend"
python -m gateway.launcher
python -m ops.launcher
python -m management.launcher         # 编辑态服务
python -m runtime.launcher        # 运行态服务
python -m backend.mcp.launcher            # MCP服务
```

## 性能和可扩展性

### 异步架构
- 基于asyncio的高性能异步处理
- 线程安全的并发处理机制
- 针对分布式任务队列优化

### 缓存策略
- 多层缓存提升响应速度
- Redis用于会话和临时数据
- Elasticsearch用于搜索结果缓存

### 负载均衡
- 智能并发限制
- 资源池管理
- 自动扩展能力

详细的后端开发指南，请参阅 [开发者指南](../developer-guide/overview)。