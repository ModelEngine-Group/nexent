# 前端架构概览

Nexent 的前端采用现代 React 技术构建，为 AI 智能体交互提供响应式和直观的用户界面。

## 技术栈

- **构建与路由** — Vite 构建静态应用，React Router 在浏览器中处理页面导航。
- **语言**: TypeScript
- **UI库**: React 19 + Ant Design 6 + Assistant UI + Tailwind CSS
- **状态管理**: React Hooks + zustand + TanStack Query
- **国际化**: react-i18next
- **HTTP 客户端** — 浏览器通过 Fetch 调用同源 API，Nginx 将浏览器 API 请求转发给 Gateway。

## 目录结构

```
frontend/
├── app/                          # 页面组件
│   └── [locale]/                 # 国际化路由 (zh/en)
│       ├── newchat/              # 聊天界面 (assistant-ui)
│       ├── agents/               # 智能体配置与调试
│       ├── agent-repository/     # 指向 agent-space 的历史路由
│       ├── agent-space/          # 智能体空间
│       ├── agent-tasks/          # 智能体自动化任务
│       ├── aidp-knowledges/      # 指向 knowledges 的历史路由
│       ├── evaluation/           # 智能体评测
│       ├── knowledges/           # 知识库管理
│       ├── models/               # 模型配置
│       ├── memory/               # 记忆管理
│       ├── market/               # 智能体市场
│       ├── mcp-space/            # MCP 工具空间
│       ├── skill-space/          # 技能空间
│       ├── oauth/                # OAuth 回调页
│       ├── owner-manage/         # 平台所有者管理
│       ├── resource-manage/      # 资源管理
│       ├── share/                # 分享页
│       ├── users/                # 用户中心
│       └── layout.client.tsx     # 客户端布局
├── components/                    # 可复用UI组件
│   ├── agent/                    # 智能体相关组件
│   ├── auth/                     # 认证相关组件
│   ├── navigation/               # 导航组件
│   ├── permission/               # 权限控制组件
│   ├── providers/                # 上下文提供者
│   ├── settings/                 # 设置组件
│   └── ui/                       # 基础UI组件库
├── const/                        # 常量定义（错误码、页面配置等）
├── contexts/                     # React Context 定义
├── ext_components/               # 外部集成组件（AIDP 等）
├── features/                     # 业务功能模块（智能体自动化等）
├── services/                     # API服务层
│   ├── api.ts                    # API基础配置（端点与请求封装）
│   ├── authService.ts            # 认证服务
│   ├── conversationService.ts    # 对话服务
│   ├── agentConfigService.ts     # 代理配置服务
│   ├── knowledgeBaseService.ts   # 知识库服务
│   ├── modelService.ts           # 模型服务
│   ├── mcpService.ts             # MCP 工具服务
│   ├── skillService.ts           # 技能服务
│   └── uploadService.ts          # 文件上传服务（等 30+ 个服务）
├── hooks/                        # 自定义React Hooks
├── stores/                       # zustand 全局状态
├── lib/                          # 工具库
├── types/                        # TypeScript类型定义
├── styles/                       # 全局样式（CSS）
├── tests/                        # 单元测试
├── utils/                        # 工具函数
├── public/                       # 静态资源
│   └── locales/                  # 国际化文件 (zh/en)
├── spa/main.tsx                  # 应用入口和浏览器路由
├── scripts/static-pages.mjs      # React Router 与 Nginx 共用的页面清单
└── vite.config.mjs               # 前端构建和本地开发服务器配置
```

## 架构职责

### **展示层**
- 用户界面和交互逻辑
- 基于组件的可复用架构
- 多设备响应式设计

### **服务层**
- 封装API调用和数据转换
- 处理与后端服务的通信
- 管理错误处理和重试逻辑

### **状态管理**
- 使用React Hooks管理组件状态
- Context提供者管理全局状态
- 流式响应的实时更新

### **国际化**
- 支持中英文语言切换
- 动态语言切换
- 本地化内容和UI元素

### **路由管理**

React Router 按语言和页面路径匹配路由，并读取 Agent、评估和分享会话的 ID。Nginx 使用同一次构建生成的页面规则，用户直接打开或刷新已匹配的深链接都能进入对应页面。缺失的静态文件和未知页面返回 404。

## 核心特性

### 实时聊天界面
- 流式响应处理
- 消息历史管理
- 多模态输入支持（文本、语音、图像）

### 配置管理
- 模型提供商配置
- 智能体行为自定义
- 知识库管理

### 响应式设计
- 移动优先方法
- 自适应布局
- 触摸友好交互

### 静态资源

Vite 按页面拆分代码，浏览器按需加载。Nginx 直接提供镜像内的静态文件，浏览器可缓存带有内容哈希的资源。

## 开发工作流

### 设置
```bash
cd frontend
npm ci --legacy-peer-deps
npm run dev
```

### 生产构建

在 `frontend/` 中运行 `npm run build`，构建结果写入 `frontend/dist/`。在同一目录运行 `npm start` 可以本地预览。生产镜像 `nexent-web` 由 Nginx 提供服务，固定使用 3000 端口，HTTP 和内置 HTTPS 二选一。

部署到 `/nexent` 等子路径时，在部署配置中设置 `NEXT_PUBLIC_BASE_PATH=/nexent`。同一个 Web 镜像可用于根路径和子路径。管理员可以在部署后修改应用品牌。

### 代码质量
- ESLint 代码检查（`npm run lint`）
- Prettier 代码格式化（`npm run format`）
- TypeScript 类型安全（`npm run type-check`）
- 一键检查：`npm run check-all`（type-check + lint + format:check + build）

## 集成点

### 后端通信
- RESTful API 调用
- WebSocket 实时功能
- 身份验证和授权
- 错误处理和用户反馈

### 外部服务
- 模型提供商 API
- 文件上传和管理
- 语音处理集成
- 分析和监控

详细的开发指南和组件文档，请参阅 [开发者指南](../developer-guide/overview)。
