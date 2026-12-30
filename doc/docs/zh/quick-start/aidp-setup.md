# 安装前对接 AIDP

Nexent 默认使用内置知识库，也可以在部署时接入华为 AI 数据平台（AI Data Platform，简称 AIDP）。**同一套 Nexent 环境不能同时启用内置知识库和 AIDP 知识库。**

## 1. 核对配套版本 {#versions}

安装或升级前，请核对 AIDP 的完整版本号。Nexent 与 AIDP 必须按下表指定的版本配套使用。

| Nexent 版本 | 必须配套使用的 AIDP 版本 |
| --- | --- |
| `2.10.x` | `26.2.RC1` |

## 2. 在 AIDP 中创建密钥 {#key}

Nexent 使用访问密钥连接 AIDP，管理和检索知识库。请确认部署 Nexent 的服务器或集群可以访问 AIDP 服务地址。

1. 使用 `admin` 账号登录 AIDP。
2. 在左侧菜单栏单击 **API密钥**。
3. 在密钥管理页面单击 **创建API Key**。
4. 填写 **名称** 和 **描述**。例如，名称填写 `NexentKnowledge`，描述填写“供 Nexent 管理和检索知识库”。
5. 单击 **新增**。创建成功后，复制并妥善保存密钥值，稍后将其填入 `AIDP_API_KEY`。

## 3. 填写部署配置 {#configure}

使用 Docker 或 Kubernetes 部署时，**请修改 `deploy/env/.env`**。`deploy/env/.env.example` 是配置模板，请保留原样。

下载源码或解压离线安装包后，进入包含 `deploy.sh` 的 Nexent 根目录。若 `deploy/env/.env` 已存在，请直接打开该文件。首次安装且文件不存在时，先执行以下命令。

```bash
cp deploy/env/.env.example deploy/env/.env
```

在 `deploy/env/.env` 中设置以下四项。将示例地址和 `<密钥值>` 替换为实际的服务地址和密钥，保留其他配置。

```dotenv
ENABLE_AIDP_KNOWLEDGE=true
AIDP_SERVER_URL=https://aidp.example.com
AIDP_API_KEY=<密钥值>
AIDP_TENANT_ID=aidp
```

| 配置项 | 填写说明 |
| --- | --- |
| `ENABLE_AIDP_KNOWLEDGE` | 设为 `true` 启用 AIDP 知识库。默认值 `false` 表示使用内置知识库。 |
| `AIDP_SERVER_URL` | 填写 AIDP 服务地址，包含 `http://` 或 `https://`。如服务指定了端口，请一并填写。 |
| `AIDP_API_KEY` | 用第 2 步中复制的密钥值替换 `<密钥值>`，去掉尖括号。 |
| `AIDP_TENANT_ID` | 当前版本固定为小写的 `aidp`。 |

如果使用 `--reuse-from` 复用旧部署的配置，脚本会用旧目录中的配置覆盖当前配置。请在部署前核对**旧目录**下 `deploy/env/.env` 中的上述四项。

保存 `deploy/env/.env`，按 [Docker 安装部署](./installation.md)或 [Kubernetes 安装部署](./kubernetes-installation.md)中的步骤运行部署命令。已有环境修改配置后，需按原部署方式重新部署应用。

## 4. 验证对接结果

1. 登录 Nexent，在左侧导航栏选择 **知识库配置**，确认知识库列表加载成功。首次使用时，列表可能为空。
2. 单击 **新建知识库**，确认页面包含 **配置参数** 和 **添加本体库（可选）** 两个步骤。

<div style="display: flex; justify-content: left;">
  <img src="../user-guide/assets/aidp/setup.png" style="width: 100%; height: auto;" alt="通过新建知识库页面的添加本体库步骤检查对接结果" />
</div>

要验证检索功能，请[创建知识库](../user-guide/aidp-knowledge/create.md)并[导入文件](../user-guide/aidp-knowledge/import.md)。文件状态变为 **已入库** 后，将知识库[添加到智能体并执行检索测试](../user-guide/agent-configuration/aidp-retrieval.md#select)，检查能否查到文件中的内容。

| 现象 | 处理方法 |
| --- | --- |
| 仍显示内置知识库页面 | 核对实际部署目录中 `deploy/env/.env` 的开关是否为 `true`，并确认已重新部署应用。 |
| 缺少菜单或操作按钮 | 请租户管理员检查当前账号的页面权限和操作权限。 |
| 无法加载列表或提示无权访问 | 核对配套版本、服务地址和端口，确认网络连通、密钥有效，且 `AIDP_TENANT_ID=aidp`。 |
