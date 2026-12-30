# Connect to AIDP before installation

Nexent uses its built-in knowledge base by default. You can connect to Huawei AI Data Platform (AIDP) during deployment. **A single Nexent deployment cannot enable both the built-in knowledge base and AIDP knowledge bases.**

## 1. Check the required versions {#versions}

Before installing or upgrading Nexent, check that the full AIDP version number matches the required version below.

| Nexent version | Required AIDP version |
| --- | --- |
| `2.10.x` | `26.2.RC1` |

## 2. Create an access key in AIDP {#key}

Nexent uses an access key to manage and search knowledge bases in AIDP. Check that the server or cluster running Nexent can reach the AIDP service.

1. Sign in to AIDP as `admin`.
2. Select **API密钥** (API keys) in the left menu.
3. Click **创建API Key** (Create API Key).
4. Enter a **名称** (Name) and **描述** (Description). For example, use `NexentKnowledge` and “Allow Nexent to manage and search knowledge bases.”
5. Click **新增** (Add). Copy the key value and store it securely. You will enter it in `AIDP_API_KEY`.

## 3. Configure the deployment {#configure}

For both Docker and Kubernetes, **edit `deploy/env/.env`**. Leave the template, `deploy/env/.env.example`, unchanged.

After downloading the source or extracting the offline package, go to the Nexent root directory containing `deploy.sh`. Open the existing `deploy/env/.env` file. For a new installation without this file, create it first with the following command.

```bash
cp deploy/env/.env.example deploy/env/.env
```

Set these four entries in `deploy/env/.env`. Replace the example address and `<key-value>` with your service address and key. Keep the other settings intact.

```dotenv
ENABLE_AIDP_KNOWLEDGE=true
AIDP_SERVER_URL=https://aidp.example.com
AIDP_API_KEY=<key-value>
AIDP_TENANT_ID=aidp
```

| Setting | What to enter |
| --- | --- |
| `ENABLE_AIDP_KNOWLEDGE` | Set to `true` for AIDP. The default value, `false`, enables the built-in knowledge base. |
| `AIDP_SERVER_URL` | Enter the AIDP service address, including `http://` or `https://` and the port if required. |
| `AIDP_API_KEY` | Replace `<key-value>`, including the angle brackets, with the key value copied in step 2. |
| `AIDP_TENANT_ID` | This release requires the lowercase value `aidp`. |

If you use `--reuse-from`, the installer replaces the current configuration with the previous one. Check these four entries in `deploy/env/.env` in the **previous deployment directory** before running the installer.

Save `deploy/env/.env` and follow the instructions for [Docker installation](./installation.md) or [Kubernetes installation](./kubernetes-installation.md). For an existing installation, redeploy the application using the original deployment method to apply the changes.

## 4. Verify the connection

1. Sign in to Nexent and select **Knowledge Base Configuration** in the left navigation. Check that the list loads. It can be empty on first use.
2. Click **New knowledge base** and check that the page includes **Configuration** and **Add ontology (optional)**.

<div style="display: flex; justify-content: left;">
  <img src="../user-guide/assets/aidp/setup.png" style="width: 100%; height: auto;" alt="Verifying the optional ontology step in the knowledge base wizard" />
</div>

To verify retrieval, [create a knowledge base](../user-guide/aidp-knowledge/create.md) and [import a file](../user-guide/aidp-knowledge/import.md). Once the file is **Ingested**, [add the knowledge base to an agent and test retrieval](../user-guide/agent-configuration/aidp-retrieval.md#select). Check that the results include content from the file.

| Symptom | What to check |
| --- | --- |
| The built-in knowledge base still appears | Check that the switch in `deploy/env/.env` in the active deployment directory is `true` and that you redeployed the application. |
| A menu or action is missing | Ask the tenant administrator to check your page and action permissions. |
| A list fails to load or access is denied | Check the version pairing, address, port, connectivity and access key. Verify that `AIDP_TENANT_ID=aidp`. |
