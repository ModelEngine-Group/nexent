# Nexent Kubernetes Helm Charts

Kubernetes deployment uses two independent releases with disjoint resource ownership:

- `nexent-infrastructure`: Elasticsearch, PostgreSQL, Redis, MinIO, infrastructure credentials, and PostgreSQL bootstrap SQL.
- `nexent`: Config, Runtime, MCP, Northbound, Web, Terminal, Monitoring, and application-owned shared resources.

Fresh installations are supported. If the deployment script detects a legacy `nexent` release that still owns infrastructure resources, it stops instead of attempting an in-place migration.

## Prerequisites

- Kubernetes cluster (e.g., Minikube, K3s, Docker Desktop)
- Helm 3+
- kubectl configured with cluster access

## Quick Start

From the repository root, run the root deployment entrypoint:

```bash
bash deploy.sh k8s
```

## Commands

| Command | Description |
|---------|-------------|
| `bash deploy.sh k8s` | Detect a first installation or upgrade and deploy both releases in dependency order |
| `bash deploy.sh k8s --release-scope infrastructure` | Install or upgrade infrastructure only |
| `bash deploy.sh k8s --release-scope nexent` | Verify infrastructure and install or upgrade Nexent only |
| `bash uninstall.sh k8s` | Uninstall Nexent first, then infrastructure |
| `bash uninstall.sh k8s --release-scope nexent` | Uninstall the application release only |
| `bash uninstall.sh k8s --release-scope infrastructure` | Uninstall infrastructure only when Nexent is absent |
| `bash uninstall.sh k8s clean` | Clean Helm state only (fixes stuck releases) |
| `bash uninstall.sh k8s delete` | Uninstall the Helm release and request namespace deletion |
| `bash uninstall.sh k8s delete-all` | Uninstall the Helm release, request namespace deletion, and delete local PV data |

### Usage Examples

```bash
# Interactive first installation or automatic upgrade with saved settings
bash deploy.sh k8s

# Upgrade infrastructure and application in dependency order
bash deploy.sh k8s --release-scope all

# Operate either release independently
bash deploy.sh k8s --release-scope infrastructure
bash deploy.sh k8s --release-scope nexent

# Non-interactive deployment with dynamic RWX storage
bash deploy.sh k8s --defaults \
  --persistence-mode dynamic \
  --storage-class <rwx-storage-class>

# Non-interactive deployment with pre-created claims
bash deploy.sh k8s --defaults \
  --persistence-mode existing \
  --existing-claim-prefix <claim-prefix>

# Add terminal to the default component set
bash deploy.sh k8s --components infrastructure,application,terminal

# Use mainland China image sources
bash deploy.sh k8s --image-source mainland

# Use local latest Nexent images
bash deploy.sh k8s --image-source local-latest

# Use a specific StorageClass with the short alias
bash deploy.sh k8s --sc fast-storage

# Clean helm state (fixes stuck releases)
bash uninstall.sh k8s clean

# Uninstall but preserve data
bash uninstall.sh k8s

# Uninstall and keep local PV data without prompting
bash uninstall.sh k8s --keep-local-data --keep-namespace

# Delete namespace after uninstall
bash uninstall.sh k8s --delete-namespace true

# Delete local PV data after uninstall
bash uninstall.sh k8s --delete-local-data true

# Complete uninstall including namespace and local PV data
bash uninstall.sh k8s delete-all

# Complete uninstall but preserve local PV data
bash uninstall.sh k8s delete-all --keep-local-data
```

K8s deployments read runtime configuration from `deploy/env/.env`, the same file used by Docker. Before every deployment, existing values, comments, ordering, and old-only variables are preserved while assignments newly introduced by the current `deploy/env/.env.example` are appended. If `.env` is missing, the deploy script first reuses legacy `docker/.env`, then falls back to the current template. A readable template is required before deployment starts. Do not edit generated Helm values by hand; they are recreated from the merged `deploy/env/.env` and deployment options.

Config, Runtime, MCP, and Gateway load every variable declared in `.env` through the backend-only `nexent-env` Secret, including newly added variables without a Helm mapping. Config and Runtime additionally load `deploy/env/monitoring.env` through `nexent-monitoring-env`. These scopes match the production Docker Compose configuration. Web and infrastructure do not reference either complete env Secret; they keep their service-specific environment configuration.

Internal MCP authentication uses `NEXENT_MCP_INTERNAL_TOKEN`. The deployment script carries an existing `TOKEN` assignment forward when the new key is missing. For direct Helm upgrades, move any existing `nexent-common.config.voiceService.token` override to `nexent-common.secrets.mcpInternalToken`. When `NEXENT_MCP_INTERNAL_TOKEN` is present in the deployment environment file, it takes precedence over the Helm value.

Environment precedence, from lowest to highest, is the existing ConfigMap, `.env`, `monitoring.env` where applicable, finalized deployment credentials, and explicit container environment settings. Kubernetes mode, namespace, SQL startup/checksum, selected MCP/sandbox images, and sandbox execution level remain deployment-controlled. Env files use the existing trusted Bash-compatible syntax: empty strings, quoting, JSON, substitutions, and multiline strings are preserved. Only variables assigned in the file are emitted; unrelated exported host variables are excluded.

Application Secret values are rendered after credentials are finalized and written atomically with mode `0600`. The chart exposes `nexent-common.envFiles.rootData` and `monitoringData` as Base64-encoded string mappings; both default to `{}` so direct Helm rendering works without generated env files. Editing `.env` takes effect on the next deployment, when the environment checksum replaces backend Pods. Fresh Secret maps also remove deleted variables. Generated values contain sensitive configuration and must stay outside Git and shared logs.

Ordinary backend configuration is injected through the file Secrets. The common ConfigMap and chart values supply defaults for omitted keys and direct Helm installs. The runtime renderer also sets the timezone, the Web share URLs, the browser cookie setting, and Management's upload limit. Redis URL and part-processor count also supply the runtime-state Redis fallback and derived worker concurrency.

Gateway issues browser session cookies. The application chart setting `nexent-web.config.authCookieSecure` defaults to `true`. For a plain HTTP installation, set `NEXENT_AUTH_COOKIE_SECURE=false` in `deploy/env/.env`, as in the example file. Web HTTPS and an explicit HTTPS public origin always enable Secure cookies. If an ingress terminates TLS, set `NEXENT_WEB_PUBLIC_ORIGIN` to the external HTTPS origin, or use `global.webPublicOrigin` with direct Helm.

Web uses `SHARE_BASE_URL` for conversation share links, then falls back to `NEXT_PUBLIC_SHARE_BASE_URL` and the current browser origin. For direct Helm installs, use `nexent-web.config.shareBaseUrl` and `nexent-web.config.nextPublicShareBaseUrl`.

New deployments default to `dynamic`. The charts create PVCs and let Kubernetes select the default StorageClass when no class is specified. An explicit `--persistence-mode` takes precedence over the saved mode in `deploy/k8s/deploy.options`; without either, the built-in default applies. When using Helm directly to upgrade an existing release with local storage, carry its storage overrides forward.

When `--persistence-mode local` is used, Nexent renders static PVs with `hostPath` and `DirectoryOrCreate`; the chart does not pin these workloads to a node. Use this mode only on a single-node cluster so backend Pods see the same workspace. On multiple nodes, use `dynamic` or `existing` with actual shared RWX storage. In local mode, shared workspace data uses `/var/lib/nexent`, shared skills use `/var/lib/nexent-data/skills`, Web project configuration uses `/var/lib/nexent-data/project-config`, and service data uses `/var/lib/nexent-data/nexent-*` by default.

Config, Runtime, and MCP share the `nexent-ssh-keys` PVC at `/opt/ssh-keys`, mounted read-only. Their init containers and the bootstrap Job use the same mount. In local mode the host directory defaults to `/var/lib/nexent-data/nexent-ssh-keys`. In `existing` mode, provision a shared filesystem PVC and set `global.sharedStorage.sshKeys.existingClaim` or use `--existing-claim-prefix` with the deployment script.

Config, Runtime, and Northbound use `/health/live` startup probes, while Web probes `/healthz` on port 3000 using its configured protocol. Each service waits 30 seconds before its first startup check; the following probe budget is five minutes (`periodSeconds: 5`, `failureThreshold: 60`) so cold starts and Python imports do not trigger a premature liveness restart. Operators can override each delay independently, for example with `--set nexent-runtime.probes.startup.initialDelaySeconds=60`.

Config remains a single-replica workload. The application chart defaults to three Runtime replicas and uses `Recreate`. Each Runtime container requests 500m CPU and 256Mi memory, with limits of 2 CPUs and 2Gi memory.

After startup, Runtime uses TCP port 5014 for both liveness and readiness so slow HTTP responses under load do not trigger restarts or remove Pods from service. A stalled event loop can still accept TCP connections, so monitor HTTP health and request latency separately.

Set `nexent-web.replicaCount` to run multiple Web Pods with the same image and configuration (default `1`). Web uses `Recreate` for Pod template updates. Schedule downtime until the new Pods are ready. During a protocol or image change, the Service serves one protocol and one version of the bundled assets at a time. Each Pod rotates its own files under `web/<Pod UID>/` on the logs PVC. Cross-node replicas require a filesystem that supports concurrent writes from those nodes. See the [Kubernetes log paths](../../../../doc/docs/en/quick-start/kubernetes-installation.md#view-logs).

### Kubernetes SYSTEM Sandbox

Set `global.sandboxProvider: kubernetes` in this chart's `values.yaml` and deploy with the project script. Kubernetes SYSTEM creates one sandbox Pod per Runtime Pod on first use. Existing Agent sandbox policies at the `docker` level select the Kubernetes provider when this setting is enabled.

After verifying that the cluster's CNI enforces the sandbox policies, run `bash deploy.sh k8s --sandbox-network-policy-verified` from the repository root. The flag applies to this deployment only. For direct Helm use, pass `--set global.sandboxNetworkPolicyVerified=true` after the same checks. Use shared RWX workspace storage, or set `global.sandboxSingleNodeDevelopment: true` for a single-node development cluster. The sandbox image configured for Nexent must be available to Kubernetes when the first Agent run needs it.

For restricted egress, configure the Runtime environment with `NEXENT_SANDBOX_NETWORK=restricted`. Set `NEXENT_SANDBOX_PROXY_PROTECTED_CIDRS` to the comma-separated Pod, Service, node, and platform control ranges that must remain outside the business allowlist. Confirm `NEXENT_SANDBOX_RESTRICTED_VERIFIED=true` after the target topology verifies direct egress denial, authorized proxy and callback traffic, and denial of traffic through another Runtime's proxy. Restricted Docker deployments also require a containerized Runtime with forwarding disabled.

The Runtime image includes Squid and keeps its upstream listener on loopback. The sandbox policy permits proxy TCP port 19091 only to Runtime Pods. Runtime verifies the source Pod and its container generation before relaying each new connection. Unrenewed policy leases close forwarding within 12 seconds, and the administrator's applied version requires agreement among all unexpired Runtime receipts.

Before deploying Runtime, use the same namespace and values as the intended release to render the sandbox policies. Disable only the Runtime subchart during rendering and select the policy template.

```bash
helm template nexent ./helm/nexent -f ./helm/nexent/values.yaml \
  --set global.sandboxProvider=kubernetes,nexent-runtime.enabled=false \
  --show-only charts/nexent-common/templates/sandbox-network-policy.yaml
```

Apply those policies before running the target-cluster probes. Check an independently reachable target, allowed Runtime control and callbacks, blocked offline egress, and blocked access between independently owned sandboxes. Check other policies in the namespace because their allow rules are additive. Repeat verification when the CNI, policies, or relevant topology changes.

From a restricted sandbox, check that direct UDP and TCP queries to port 53 fail for the DNS Service, its endpoints and any node-local resolver. Verify the same queries succeed from an online control Pod. The restricted sandbox uses the Runtime Pod IP for callbacks (5014) and proxy traffic (19091). Verify that Runtime can reach the sandbox control port (8080). If any probe fails, leave verification disabled.

To enable workspace commands for a dedicated published agent, verify offline egress and use an image with the matching launcher and task guard. Add the exact identity under the existing `global` key.

```yaml
global:
  sandboxShellGrants:
    - tenant_id: "team"
      agent_id: 7
      version_no: 2
      access: read
```

The default list is empty. A nonempty list selects restricted commands only on the existing Kubernetes SYSTEM sandbox. Use `read` for queries, `write` to permit changes in outputs and tmp, or `python` to also allow the existing kernel. An explicit agent policy must permit these operations. No additional workload, volume or role is required. To withdraw access, drain active runs and upgrade with `global.sandboxShellGrants=[]`. Keep unresolved runs and their execution references intact.

### Deploying During an Idle Window

Run `bash deploy.sh k8s` during an idle window. The wrapper checks the `nexent` Helm release and its Config Deployment before changing configuration. A deployed release with a positive desired Config replica count and all replicas ready triggers an upgrade, even at the same version. Existing application Pods stay running until bootstrap completes.

With no application release, the wrapper checks Deployments, PVCs and cluster PVs for residual data. It needs permission to list these resources. A clean installation skips backup. Separately installed infrastructure and explicitly selected external claims can be reused. Resolve incomplete releases, paused applications, unexpected storage or query errors before retrying.

Reserve the database, Redis keyspace, and workspace for one Nexent application release. The script needs permission to exec into the PostgreSQL Deployment and manage the release's bootstrap Job. Runtime file logs are under `/mnt/nexent-data/logs/<pod-name>` inside its container.

Before bootstrap, the script checks for unfinished bootstrap Jobs, legacy Runtime maintenance Jobs, and their Pods from earlier attempts. If bootstrap or the pre-activation lock check fails, resolve the reported issue and rerun the application deployment during an idle window. An unfinished Job from the earlier attempt must finish or be stopped before the retry.

If an unexpected shutdown leaves abandoned work that requires repair, pause the business Deployments and wait for their Pods and any previous bootstrap or maintenance writers to exit. Provision a one-off Pod using the Management image and the release's database and Redis configuration. Mount the same workspace PVC at `/mnt/nexent`, carry over any custom `AGENT_WORKSPACE_ROOT`, and use a service account that can list Deployments and Pods in the release namespace. In the Pod, run `python -m deploy.sql.tools.recover_runtime_offline --namespace <namespace> --release <release>`. Complete repair separately before running the deployment script. Routine idle-window scaling uses the deployment script alone.

### Upgrade with bootstrap while the existing application runs

Pause writes and scheduled jobs, drain requests and verify that skipped storage will remain compatible and available in place. Keep the current storage settings and make sure the bootstrap Pod can mount the same PVCs concurrently. Run the wrapper from the target release.

```bash
bash deploy.sh k8s
```

The wrapper backs up configuration, image references, a streamed PostgreSQL physical backup and the mounted Skills and project configuration PVCs to a unique directory under `~/nexent-backups/` on the machine running the command. Add `--backup-dir /mnt/backup/nexent` to change the parent directory. After infrastructure checks, the wrapper prepares the original Supabase source when required. A one-time Management Job then applies the deployment SQL in filename order, importing credentials at the account sections of v2.9.0. The bootstrap Job synchronizes official Skills, imports environment settings, checks the same SQL checksums, applies pending files, prepares tools and Skills and publishes Workbench. Fresh and already migrated instances use the bootstrap Job directly. Bootstrap and cleanup must succeed before the single application Helm upgrade. There is no preliminary scale-down. Instance replacement can still interrupt service.

Use `--release-scope nexent` to reuse the infrastructure release. See the [upgrade guide](../../../../doc/docs/en/quick-start/kubernetes-upgrade-guide.md) for verification and recovery. Leave writes paused until acceptance checks pass.

### Direct Application Upgrade

Use `--direct-upgrade` during an idle window on an initialized application release. The script checks that the existing `nexent-config` Deployment belongs to the release and has a positive replica count. It acquires the deployment lock, checks for earlier deployment Jobs that may still be running, and verifies bound RWX volumes for multiple Runtime replicas. It then runs one application Helm upgrade and waits for the enabled Deployments to become ready.

```bash
bash deploy.sh k8s --defaults --release-scope nexent --direct-upgrade --runtime-replicas 4
```

Omit `--runtime-replicas` to use the existing replica selection rules for `values.yaml` and saved configuration. With the default release scope `all`, the script upgrades the infrastructure release before the application upgrade. The flag applies only to the current command.

Direct upgrade skips the automatic backup, bootstrap Job, official skill synchronization, and system Agent initialization. The SQL migration Job checks for pending SQL and Config waits for the target migration records. Use the default deployment for first installation and updates that require bootstrap. Plan a maintenance window for incompatible database changes.

If the Pod templates stay the same, a replica count change only adds or removes Runtime Pods. Changes to an image, configuration, or Secret can replace Pods according to each Deployment's strategy. Services using `Recreate` can be temporarily unavailable.

### Fixed Runtime Replicas

To change the fixed Runtime count on an application release already using shared storage, edit `nexent-runtime.replicaCount` in this chart's `values.yaml` and run the deployment script in an idle window. The default flow backs up the application and runs bootstrap before applying the new count. Use `--direct-upgrade` to change only the count on a healthy, initialized deployment.

```bash
bash deploy.sh k8s --release-scope nexent --defaults
```

You can also set the count explicitly for a deployment.

```bash
bash deploy.sh k8s --release-scope nexent --defaults --runtime-replicas 3 \
  --persistence-mode dynamic --storage-class my-rwx-storage
```

An explicit `--runtime-replicas` takes precedence. Without it, a changed count in `values.yaml` takes precedence over the saved `runtimeReplicas` in `deploy/k8s/deploy.options`. Subsequent deployments reuse the saved count while the chart value is unchanged. For older saved options, the script treats `1` as the previous chart value. Use the release's current persistence settings. To return to a single replica, set the count to `1` and redeploy during an idle window.

More than one Runtime replica requires an RWX-capable StorageClass in `dynamic` mode or precreated PVCs in `existing` mode. The deployment identity needs read access to the Runtime PVCs and their bound PVs. Before starting bootstrap writes, the script requires the workspace, skills, memory-plugin, logs, and trajectory volumes to be `Bound` with `ReadWriteMany` access and `Filesystem` volume mode. PVs with `spec.local` remain unsupported. A `hostPath` PV that meets these checks can be used for single-node deployments. For multi-node deployments, verify cross-node reads and writes on the backing storage. With existing storage, the workspace, skills, and logs claim names honor `--existing-claim-prefix`. The memory-plugin and trajectory claims use `nexent-memory-plugins` and `nexent-trajectory`.

Budget threads, database and Redis connections, object storage, and downstream model traffic for the total number of Runtime processes.

## Deploy Options

| Option | Description | Values |
|--------|-------------|--------|
| `--release-scope` | Helm release scope | `all` (default), `infrastructure`, or `nexent` |
| `--components` | Comma-separated deployment components | `infrastructure`, `application`, `terminal`, `monitoring` |
| `--port-policy` | Host exposure policy | `development` or `production` |
| `--image-source` | Image reference source | `general`, `mainland`, or `local-latest` |
| `--registry-profile` | Legacy registry profile option | `general` or `mainland`; maps to `--image-source` |
| `--monitoring-provider` | Remote provider when `monitoring` is selected | `otlp`, `phoenix`, `langfuse`, `langsmith` |
| `--use-local-config` | Reuse saved local deployment config | Flag |
| `--reconfigure` | Run interactive configuration using saved local config as defaults | Flag |
| `--config` | Open the interactive deployment configuration | Flag |
| `--is-mainland` | Legacy network location option | `Y` maps to `--image-source mainland`; `N` maps to `general` |
| `--version` | Application version | Version tag (auto-detected from `backend/contracts/constants/environment.py` if not set) |
| `--deployment-version` | Legacy deployment version | Both versions use `infrastructure,application`; `full` enables local authentication |
| `--persistence-mode` | Persistent volume mode | `dynamic` (default), `local`, or `existing` |
| `--runtime-replicas` | Fixed Runtime replica count | Positive integer |
| `--backup-dir` | Parent directory for automatic upgrade backups on the machine running the wrapper | `~/nexent-backups/` |
| `--verify-script` | Executable to verify the upgraded application, called with `k8s` | Manual verification |
| `--direct-upgrade` | Update an initialized application release without automatic backup or bootstrap | Off |
| `--storage-class` | StorageClass for PV/PVC binding | Dynamic PVCs use the cluster's default StorageClass if omitted; aliases `--storageclass`, `--storage-class-name`, `--sc` |
| `--local-path` | Base host path for local PVs except workspace | Path; default `/var/lib/nexent-data` |
| `--local-node-name` | Deprecated compatibility option | Ignored; local mode uses hostPath and does not require nodeAffinity |
| `--existing-claim-prefix` | Prefix for existing PVC names | Renders as `<prefix>-<component>` |

## Uninstall Options

| Option | Description | Values |
|--------|-------------|--------|
| `--release-scope` | Helm release scope; infrastructure-only removal is dependency protected | `all` (default), `infrastructure`, or `nexent` |
| `--delete-data` | Compatibility option for cleanup after Helm uninstall fails | `true` or `false` |
| `--delete-volumes` | Alias for `--delete-data` | `true` or `false` |
| `--remove-volumes` | Alias for `--delete-data true` | Flag |
| `--keep-volumes` | Alias for `--delete-data false` | Flag |
| `--delete-pvc` | Delete the selected releases' dynamic PVCs after Helm uninstall | `true` or `false` (default) |
| `--delete-local-data` | Delete local PV data under `/var/lib/nexent` and `/var/lib/nexent-data` after Helm uninstall | `true` or `false` |
| `--remove-local-data` | Alias for `--delete-local-data true` | Flag |
| `--keep-local-data` | Alias for `--delete-local-data false` | Flag |
| `--delete-namespace` | Delete the Kubernetes namespace after Helm uninstall | `true` or `false` |
| `--remove-namespace` | Alias for `--delete-namespace true` | Flag |
| `--keep-namespace` | Alias for `--delete-namespace false` | Flag |
| `--namespace` | Kubernetes namespace | Namespace name; default `nexent` |

## Offline Image Package

Use the repository-level offline package builder when the target Kubernetes environment cannot pull images directly:

```bash
bash deploy/offline/build_offline_package.sh \
  --target k8s \
  --version v2.2.1 \
  --platform amd64 \
  --components infrastructure,application \
  --image-source general \
  --compress true \
  --output-dir offline-package/k8s
```

Package contents include `images/*.tar`, `load-images.sh`, root `deploy.sh` and `uninstall.sh`, the filtered `deploy/` bundle for the selected target, `deploy/sql`, `manifest.yaml`, and `checksums.txt`. Local `deploy/env/.env`, `.env.generated`, and `deploy.options` are intentionally excluded. With `--compress true`, a `nexent-offline-<target>-<platform>-<version>.zip` archive is created next to the output directory.

On a target host with access to the cluster, load images before deployment:

```bash
cd offline-package/k8s
bash deploy.sh --load-images k8s \
  --version v2.2.1 \
  --components infrastructure,application \
  --image-source general
```

For multi-node clusters, run `load-images.sh` on every node that may schedule Nexent Pods, or push the loaded images to an internal registry and deploy with matching image references.

## Deployment Components

The deployment script uses Bash TUI menus when running interactively. It first shows a component multi-select menu, then single-select menus for port policy and image source. Use `b`/Backspace to return to the previous TUI step and `q` to quit. `infrastructure` is required and is added automatically if omitted; `application` is selected by default and can be disabled for smaller deployments.

| Component | Services |
|-----------|----------|
| `infrastructure` | Elasticsearch, PostgreSQL, Redis, MinIO |
| `application` | config, runtime, mcp, northbound, web |
| `terminal` | OpenSSH terminal tool |
| `monitoring` | Optional monitoring chart; selecting it prompts for provider unless `--monitoring-provider` is passed |

User and tenant features use the existing PostgreSQL service; full mode enables authentication independently of optional components.

## Port Policy

| Policy | Kubernetes behavior |
|--------|---------------------|
| `development` | Publishes Web on NodePort 30000 and exposes selected debug services through NodePorts |
| `production` | Publishes Web on NodePort 30000, exposes the northbound entrypoint and keeps internal services as ClusterIP |

## Deployment Workflow

The root wrapper uses the following sequence for a normal application deployment.

1. Detect the deployment state. For upgrades, lock the operation and save the original configuration and image inventory.
2. Resolve the components, storage, ports and image source. Upgrades reuse saved options by default.
3. On upgrade, copy PVC files to the recovery directory before changing infrastructure.
4. Install or update `nexent-infrastructure` once, or check the existing release for `--release-scope nexent`.
5. Wait for Elasticsearch, PostgreSQL, Redis and MinIO, initialize the Elasticsearch API key and prepare application Secrets.
6. Prepare the historical account source when needed and import at v2.9.0 in the ordered SQL plan. Bootstrap synchronizes official Skills, imports environment settings, applies pending SQL, registers tools, installs missing Skills and publishes Workbench.
7. After successful bootstrap, activate application workloads and wait for readiness. Upgrades use an isolated Job and clean it up before updating the application release once.
8. Initialize the super administrator when needed. For upgrades, run the optional verification script or record that manual verification is pending.

If infrastructure readiness or Elasticsearch initialization fails, the infrastructure release is retained for retry and the Nexent release is not installed or upgraded.

### Independent Helm commands

The deployment script migrates an existing Elasticsearch Deployment from `RollingUpdate` to `Recreate` before upgrading the infrastructure release. If you run Helm directly, apply this one-time patch to the existing release's Elasticsearch Deployment before its first upgrade to this chart. Use the namespace of that release.

```bash
kubectl -n nexent patch deployment nexent-elasticsearch --type=merge --field-manager=helm \
  -p '{"spec":{"strategy":{"type":"Recreate","rollingUpdate":null}}}'
```

The deployment script is the recommended entrypoint because it generates credentials and enforces dependency ordering. For operators that manage values externally, the two releases can be upgraded independently:

```bash
helm dependency update deploy/k8s/helm/nexent-infrastructure
helm upgrade --install nexent-infrastructure deploy/k8s/helm/nexent-infrastructure \
  --namespace nexent --create-namespace \
  -f /path/to/infrastructure-values.yaml

# Wait for all four infrastructure Deployments, then initialize the ES API key
bash deploy/k8s/init-elasticsearch.sh

helm dependency update deploy/k8s/helm/nexent
helm upgrade --install nexent deploy/k8s/helm/nexent \
  --namespace nexent \
  -f /path/to/application-values-with-es-api-key.yaml
```

The two values files must contain the same PostgreSQL and MinIO credentials. `ELASTICSEARCH_API_KEY` belongs only in the application values. Do not install both charts under one release name. Official skill archives are synchronized to the workspace PVC only by `deploy/k8s/deploy.sh`; direct Helm installations must initialize `/mnt/nexent/official-skills-zip` separately.

## Image Sources And Local Config

Image source is independent from components and ports:

- `general`: uses standard public registry images and `--version`.
- `mainland`: uses mainland China registry mirror images and `--version`.
- `local-latest`: uses local `latest` Nexent images and sets local-friendly pull policy.

After successful deployment, non-sensitive deployment choices are saved to `deploy/k8s/deploy.options`. The next interactive run can reuse that config or reconfigure from scratch. Generated Helm values are runtime files and are ignored by git.

## Accessing the Application

After successful deployment:

| Service | Default Address |
|---------|-----------------|
| Web Application | `http://<node-ip>:30000` |
| SSH Terminal | localhost:30022 (if enabled) |
| Langfuse | http://localhost:30001 |
| Phoenix | http://localhost:30006 |

### Web protocol

The default Web Service forwards NodePort 30000 to Nginx on port 3000. Select HTTP with `--https-mode disabled`, or HTTPS in Nginx with `--https-mode self-signed` or `--https-mode custom`. For HTTPS, open `https://<hostname-on-certificate>:30000`. Configure public OAuth/CAS callbacks and share links with the same scheme, hostname and external port as the browser URL. Set `NEXT_PUBLIC_BASE_PATH` at deployment, or set `global.webBasePath` directly in Helm. Use the root (`/` or empty) or a subpath such as `/team_1/web-v2~x`. Each slash-delimited segment accepts only ASCII letters, digits, underscores, hyphens, and tildes.

Run the following commands to find a reachable node IP and check the Web service port mapping, `3000:30000/TCP`. To use a private Service or an external TCP load balancer instead, set `nexent-web.services.web.type` to `ClusterIP` or `LoadBalancer`. Both use Service port 3000. A load balancer that requires backend NodePorts can enable `nexent-web.services.web.allocateLoadBalancerNodePorts`. Switching the Web protocol disconnects existing streams.

```shell
kubectl get nodes -o wide
kubectl get service nexent-web -n nexent
```

## Data Persistence

### Preserved Data

By default, `bash uninstall.sh k8s` removes the Helm release and retains dynamic PVCs, their namespace, and local PV data. At the dynamic PVC prompt, the exact answer `y` selects deletion. Press Enter to keep the PVCs. Use `--delete-pvc false` to keep them without a prompt. Retaining a dynamic PVC also retains its namespace, including when `delete` or `delete-all` requests namespace deletion.

Helm uses the keep policy in the installed release manifest. To retain dynamic PVCs from a release installed with an older chart, first upgrade that release with the current chart so Helm records the policy.

The following local PersistentVolumes can preserve data:

- `nexent-workspace-pv` - Shared user workspace mounted at `/mnt/nexent`
- `nexent-skills-pv` - Shared skills data mounted at `/mnt/nexent-data/skills`
- `nexent-project-config-pv` - Brand names, localized customization, and logos mounted by Management at `/mnt/nexent-data/project-config`
- `nexent-ssh-keys-pv` - Shared SSH key files mounted read-only at `/opt/ssh-keys`
- `nexent-elasticsearch-pv` - Search index data
- `nexent-postgresql-pv` - Relational database data
- `nexent-redis-pv` - Cache data
- `nexent-minio-pv` - Object storage data
- `nexent-trajectory-pv` - Local trajectory archives
- Monitoring PVs such as Phoenix and Langfuse data when those providers are selected

### Deleted Data

To remove dynamic PVCs and keep the namespace, run `bash uninstall.sh k8s --delete-pvc true --keep-namespace`. The script uninstalls the selected Helm releases and cleans up leftover workloads before requesting deletion of their dynamic PVCs. It displays a separate progress message for PVC deletion. Kubernetes can defer removal until Pods stop using the PVCs and applies the bound PV's reclaim policy to the underlying data.

Use `--delete-local-data true` or `--remove-local-data` to delete known Nexent local PV data under `/var/lib/nexent`, `/var/lib/nexent-data/skills`, `/var/lib/nexent-data/project-config`, and `/var/lib/nexent-data/nexent-*`. `delete-all` requests namespace deletion and removes local PV data by default. Use `--keep-local-data` to preserve local volume contents.

## Services

### Application Services

| Service | Description | Replicas |
|---------|-------------|----------|
| nexent-config | Configuration service | 1 |
| nexent-runtime | Runtime service | 1 |
| nexent-mcp | MCP container service | 1 |
| nexent-gateway | Northbound API service | 1 |
| nexent-web | Web frontend | 1 |

### Infrastructure Services

| Service | Description |
|---------|-------------|
| nexent-elasticsearch | Search and indexing engine |
| nexent-postgresql | Relational database |
| nexent-redis | Caching layer |
| nexent-minio | S3-compatible object storage |

### Optional Services

| Service | Description | Enabled By |
|---------|-------------|------------|
| nexent-openssh-server | SSH terminal for AI agents | `--set services.openssh.enabled=true` |
| nexent-monitoring | OpenTelemetry Collector and optional observability backend | `--set nexent-monitoring.enabled=true` |

### Monitoring

Docker and Kubernetes application deployments capture traces to the persistent
`/mnt/nexent-data/trajectory` directory by default. Set
`LOCAL_FILE_MONITORING_ENABLED=false` in `deploy/env/.env` and rerun the deployment
script to stop new local capture. Existing local traces remain available in
the observability center. For direct Helm deployments, use
`--set global.monitoring.localFileEnabled=false` to turn off local capture and
`--set global.monitoring.trajectoryReadEnabled=true` to keep historical reads.

To export new traces to a third-party provider, include the `monitoring`
component and select a provider in the deployment script. Local capture keeps its
own setting. By default, Runtime applies the remote sampling and content settings
to the third-party export. To send new Agent trajectories with the same spans
and redacted bodies as the local archive, set `OTEL_EXPORT_TRAJECTORY_CONTENT=true`
in `deploy/env/monitoring.env` or use `--set global.monitoring.exportTrajectoryContent=true`
with Helm. This requires both local capture and remote trace export.
Omit the `monitoring` component to turn off remote export.

If a saved deployment profile used the former `local_file` option, the script
loads it with remote export off and uses `LOCAL_FILE_MONITORING_ENABLED` for
local capture. For direct Helm upgrades from `global.monitoring.provider=local_file`,
set `global.monitoring.provider=otlp`, `global.monitoring.enabled=false`,
`nexent-monitoring.enabled=false`, and `global.monitoring.localFileEnabled=true`.

```bash
bash deploy.sh docker --components infrastructure,application,monitoring --monitoring-provider phoenix
bash deploy.sh k8s --components infrastructure,application,monitoring --monitoring-provider phoenix
```

The optional monitoring chart supports `otlp` for the Collector with its debug
exporter, `phoenix`, `langfuse`, and `langsmith`. For direct Helm deployments,
enable `nexent-monitoring` and select a provider. LangSmith also requires an API key.

```bash
helm upgrade --install nexent nexent \
  --set nexent-monitoring.enabled=true \
  --set global.monitoring.enabled=true \
  --set global.monitoring.provider=langsmith \
  --set global.monitoring.langsmithApiKey=lsv2_xxx
```

The monitoring subchart passes `global.monitoring.langsmithApiKey`,
`global.monitoring.langsmithProject`, and the LangSmith OTLP trace endpoint to
the Collector. If needed, override them directly with
`nexent-monitoring.collector.env.*`.

The backend receives OTLP settings through the shared `nexent-config`
ConfigMap, with `OTEL_EXPORTER_OTLP_ENDPOINT` defaulting to
`http://nexent-otel-collector:4318`. The frontend monitoring entry uses
`global.monitoring.dashboardUrl`; leave it empty to hide the entry.
Monitoring UI Services default to NodePort and can be overridden with
`nexent-monitoring.<provider>.service.type` and
`nexent-monitoring.<provider>.service.nodePort`.

## Configuration

### Customizing via values.yaml

Edit `nexent/values.yaml` or pass values via command line:

```bash
helm upgrade --install nexent nexent \
  --set images.backend.tag=v1.0.0 \
  --set global.dataDir=/custom/path
```

### Key Configuration Parameters

#### Global Settings

| Parameter | Description | Default |
|-----------|-------------|---------|
| `global.namespace` | Kubernetes namespace | `nexent` |
| `global.dataDir` | Host path for persistent data | `/var/lib/nexent-data` |
| `global.sharedStorage.workspace.size` | Shared `/mnt/nexent` PVC size | `10Gi` |
| `global.sharedStorage.workspace.localPath` | Host path for shared workspace data | `/var/lib/nexent` |
| `global.sharedStorage.skills.size` | Shared `/mnt/nexent-data/skills` PVC size | `5Gi` |
| `global.sharedStorage.skills.localPath` | Host path for shared skills data | `/var/lib/nexent-data/skills` |
| `global.sharedStorage.trajectory.size` | Trajectory PVC size | `50Gi` |
| `global.sharedStorage.trajectory.localPath` | Host path for trajectory archives | `/var/lib/nexent-data/trajectory` |
| `global.sharedStorage.trajectory.existingClaim` | Existing trajectory PVC in existing-storage mode | `nexent-trajectory` |
| `global.monitoring.trajectoryRootDir` | Runtime mount and trajectory directory | `/mnt/nexent-data/trajectory` |
| `global.sharedStorage.projectConfig.size` | Web project configuration PVC size | `1Gi` |
| `global.sharedStorage.projectConfig.localPath` | Host path for Web project configuration | `/var/lib/nexent-data/project-config` |
| `global.sharedStorage.projectConfig.existingClaim` | Existing project configuration PVC | `nexent-project-config` |
| `global.sharedStorage.sshKeys.size` | Shared SSH key PVC size | `1Gi` |
| `global.sharedStorage.sshKeys.localPath` | Host path for the SSH key directory in local mode | `/var/lib/nexent-data/nexent-ssh-keys` |
| `global.sharedStorage.sshKeys.existingClaim` | Existing SSH key PVC in existing-storage mode | `nexent-ssh-keys` |
| `nexent-config.config.fileUploadSizeLimit` | File upload limit used by Management for the persisted project configuration | `10` |
| `deploymentVersion` | Deployment version | `speed` |

#### Images

| Parameter | Description |
|-----------|-------------|
| `images.backend.repository` | Backend image repository |
| `images.backend.tag` | Backend image tag |
| `images.web.repository` | Web image repository |
| `images.web.tag` | Web image tag |
| `images.elasticsearch.repository` | Elasticsearch image |
| `images.postgresql.repository` | PostgreSQL image |
| `images.redis.repository` | Redis image |
| `images.minio.repository` | MinIO image |
| `images.mcp.repository` | MCP container image |

#### Secrets

| Parameter | Description |
|-----------|-------------|
| `secrets.ssh.username` | SSH username (for Terminal tool) |
| `secrets.ssh.password` | SSH password (for Terminal tool) |

#### MinIO

| Parameter | Description |
|-----------|-------------|
| `minio.accessKey` | MinIO access key |
| `minio.secretKey` | MinIO secret key |

## Troubleshooting

### Helm Release Stuck

If you see "Release does not exist" errors:

```bash
bash uninstall.sh k8s clean
bash deploy.sh k8s
```

### Pods Not Starting

Check pod status:

```bash
kubectl get pods -n nexent
kubectl describe pod <pod-name> -n nexent
```

### View Logs

```bash
kubectl logs -n nexent -l app=nexent-backend
kubectl logs -n nexent -l app=nexent-elasticsearch
```

### Elasticsearch Initialization Failed

Re-run the initialization script:

```bash
bash deploy/k8s/init-elasticsearch.sh
```

### Clean Up Stale PersistentVolumes

Released PVs are automatically cleaned during deployment. To manually clean:

```bash
kubectl delete pv nexent-workspace-pv nexent-skills-pv nexent-project-config-pv nexent-elasticsearch-pv nexent-postgresql-pv nexent-redis-pv nexent-minio-pv
```

Local authentication requires `nexent-common.secrets.jwtSecret`. The deploy script generates or reuses it. [Migration runbook](../../../sql/tools/supabase_to_postgres/README.md) covers historical credentials and cutover.
