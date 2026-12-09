# 静态 Web D3 隔离测试配置

本用例通过部署的公开入口访问真实的静态 Web、Gateway、Management、Runtime 和私有 MinIO 桶。用例同时访问原生 Gateway 做协议对照。准备独占测试部署，运行期间禁止其他任务对该部署发起流式请求或更新品牌。

在 `NEXENT_TEST_HOME/config/web-static-entry.yaml` 中为 `http-root`、`http-subpath`、`https-root`、`https-subpath` 四个场景分别提供配置。每个场景须有独立的 Web、Gateway 和协议配置。四组测试串行执行时可复用本批次独占的后端和数据卷，每组在退出前须恢复测试数据。以下为一个场景的结构。所有标识和地址均由本地测试环境提供。

`entry` 填写客户端真实访问的地址。`https-root` 必须通过保留公开 Host 的反向代理访问标准 HTTPS 端口 443，例如 `https://web.test`，证书须覆盖该主机名。此场景先用省略端口的 Origin 和会话 Cookie 续期，再从无 Cookie 的客户端用显式带 `:443` 的 Origin 请求同一入口。其余三个场景可使用 Docker 端口 3000 或 Kubernetes NodePort 30000。若部署显式配置了公开来源，`entry` 的协议、主机和有效端口须与该来源一致。

```yaml
releases:
  http-root:
    entry: http://web-http.test:3000
    gateway: http://gateway-http.test:5013
    owned_directory: cases/WEB-STATIC-ENTRY-D3-001/http-root
    run_id: "替换为本次32位小写十六进制标识"
    agent: {agent_id: 123, model_id: 456}
    visible_pages:
      - {route: agents/123, marker: "本次独有的 Agent 名称"}
      - {route: evaluation/456, marker: "本次评估详情可见的标识"}
      - {route: share/case-generated-id, marker: "本次分享中可见的消息"}
    public_config: {shareBaseUrl: ""}
    model_control: http://127.0.0.1:8090
    voice_provider: ws://voice-fixture.test:8091
    s3_origin: http://case-minio.test:9000
    bucket: nexent
    upload_limit_bytes: 1048576
```

每个 `owned_directory` 均位于本机测试目录内。创建 `.case-owner`，文件内容为 `WEB-STATIC-ENTRY-D3-001:<run_id>`。该目录需具备以下资源。

- `credentials.json` 保存独占的普通账号 `user` 和超级管理员 `admin`。两者均含 `email`、`password`、`user_id`。另外提供本批次的 `api_key`，以及只针对测试桶的 `s3.key`、`s3.secret`。本地认证须签发可轮换的刷新凭证，普通账号可访问三个样本。HTTPS 使用 `tls-ca.pem` 验证入口签发者，浏览器会话再通过同一地址访问。
- `project-config/` 挂载到该部署 Management 的品牌目录。使用测试独占的固定文件，保留缺失的可选标签页 Logo 以验证回退。用例临时以目录代替第二张系统 Logo 的目标文件来验证存储错误。结束时恢复原文件内容，仅删除本次创建的文件或目录。
- `upload-temp/` 提供该部署上传临时目录的共享视图，包括入口的请求体临时目录及接收方的文件临时目录。为本次 Nginx 设置与 `upload_limit_bytes` 相符的请求体上限。可使用完整的 1100 MiB 生产上限。测试以稀疏文件发送超限 multipart 请求。MinIO 的签名 Host 和地址应与入口的历史附件代理配置一致。客户端访问 MinIO 和签名 Host 不同时，可另外指定仅供生成签名 URL 的 `s3_signing_origin`。
- `logs/` 挂载本部署 Web、Gateway 与上游应用的访问日志。日志使用 `.log` 后缀并在测试期间写入。
- `upstream.jsonl` 是独占部署的实际上游观测记录。对接收刷新与聊天 SSE 的上游 ASGI 应用使用仓库的 `shared.web_static_entry_probe:observed_app` 启动工厂，在应用容器内将 `WEB_STATIC_OBSERVED_APP` 指向原 ASGI 入口，将 `WEB_STATIC_PROBE_JOURNAL` 指向共享文件。原入口为工厂时设置 `WEB_STATIC_APP_FACTORY=1`。该包装器原样执行应用，仅追加刷新请求、SSE 开始和结束事件。测试验证实际有事件写入，不接受空的观测文件。
- 为本轮普通 Agent 配置 `shared.runtime_scaling_model.fixture_server(run_id, mode="stream")` 提供的模型，开放本机 `/probe` 与 `/release/<tag>`。语音使用 `shared.web_static_entry_probe.voice_provider_app` 的独占 STT 提供方，设置 `WEB_STATIC_VOICE_TOKEN=<run_id>`。它复用现有语音协议夹具，为每次连接生成独立的交互标识。只有外部模型和语音提供方受控。
- 记录部署、账号、API Key、样本数据和临时卷的所有者。准备端负责按批次回收这些预置资源，检查原服务及工作区没有遗留。用例本身在退出时撤销登录会话、关闭流、删除本次会话和对象、还原品牌文件，并验证对象及分片清单。

脚本使用前端项目已安装的 Playwright 和 Chromium，实际打开、刷新详情页和历史链接。以最终的 Nginx 生产镜像执行，Vite 预览结果另行记载。当专属部署或资料缺失时，用例报告缺少准备资源。
