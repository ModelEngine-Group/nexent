# Runtime preparation and environment isolation

See [Case preparation execution](preparation.md) for the automatic factory call
chain and [static asset migration](static-assets-migration.md) for media placement,
inventory and pending provisioning checks.

`infra/tools/static_assets.py plan|apply|verify --test-home <external-dir>`
handles catalogued static files. Pass `--source-assets test-e2e/infra/assets` to
plan/apply from the repository-owned fixtures. Daily checks all catalog entries at D0; targeted runs check their
declared/direct references. The source suite's `test-assets.yaml` and Case prose
still need a complete reference reconciliation.

Use the repository entrypoint with Python 3.11. Bootstrap is standard-library-only, so it does not require the test environment to exist already. Install `uv`, Node.js >=22 and npm on the host first. Docker is required for deployment and Docker-dependent tests, not for inspecting a plan.

The two existing homes are machine-specific: Windows development uses `D:\work\public\nexent-test-suite`; Ubuntu Daily keeps `/home/jason/nexent-test-suite`. Running the Windows onboarding commands does not change Ubuntu's controller, configuration, or data.

```powershell
python test-e2e/infra/scripts/run-suite.py onboard --test-home D:\work\public\nexent-test-suite
# Inspect the preview first; --execute creates missing config templates only.
python test-e2e/infra/scripts/run-suite.py onboard --test-home D:\work\public\nexent-test-suite --execute
# New developers can choose their own absolute test-home path in the prompt.
python test-e2e/infra/scripts/run-suite.py onboard --interactive --execute
python test-e2e/infra/scripts/run-suite.py doctor --test-home D:\work\public\nexent-test-suite --case UT-SDK-001
# Add --live only when the local product deployment should be reachable now.
```

Onboarding never replaces an existing file, including `secrets.env`. New templates contain placeholders and do not supply working credentials or provider endpoints. Offline `doctor` checks syntax, declared configuration and selected toolchains; `doctor --live` adds bounded HTTP reachability checks. Neither command deploys the product. The entrypoint uses only `<test-home>/runtime/test-venv` for Python tests; it fails with a bootstrap hint if that environment is missing. The existing Windows environment already uses this path. Bootstrap is optional when it is usable.

```sh
python test-e2e/infra/scripts/run-suite.py bootstrap --test-home /path/outside/repo
# Add --execute to install. Without it, only the command plan is printed.
```

Bootstrap installs the backend `test` and `data-process` extras into `<test-home>/runtime/test-venv`. On a fresh checkout `uv sync` creates the machine-local `backend/uv.lock`. When the lock already exists, `uv sync --locked` validates it against the current dependency declarations. If uv reports a stale lock, run `uv lock` from `backend/` and rerun bootstrap. Bootstrap then installs the editable SDK and its declared dependencies. This second step may resolve shared versions again. Run `doctor --full` and `uv pip check --python <test-python>` afterwards. Bootstrap uses `npm ci --legacy-peer-deps` for the product frontend and plain `npm ci` for the D1/frontend and D4 packages, then installs Chromium into the local test home. It does not download an unpinned uv installer or run sudo. Linux browser OS libraries must be provisioned by the host administrator.

The product frontend's `package-lock.json` remains Git-ignored and machine-local; bootstrap does not require a project `.npmrc`. Only when that local lock is absent, bootstrap first generates it with `npm install --package-lock-only --ignore-scripts --legacy-peer-deps`. An existing lock is never silently regenerated: if it conflicts with `package.json`, `npm ci` fails for operator review. New machines can therefore resolve different allowed product dependency versions; this is not a repository-wide frozen dependency graph. D1 frontend and D4 retain their separate committed locks and install policy. Install each graph as the same non-root account that runs the suite. Never copy another checkout's `node_modules`, prune nested dependency directories from permission audits, or repair access with `chmod 777`. Bootstrap installs browsers from both the product frontend and D4 Playwright CLIs: their installed revisions need not match. Doctor exercises jsdom CSS imports and launches each selected browser locally without contacting product/provider endpoints; entry-file existence alone is not a usable-runtime check.

For a repository path migration, first finish every active test/recovery process, stop the idle Runner from accepting new work, and hold the Daily/deployment locks. Preserve effective deployment configuration, Git dirt/stashes, runtime backups and container mount inventories. Create an independent same-commit checkout, reinstall locked Node graphs, and verify the fixed-path Python environment before rebinding its editable SDK. Keep test-home and persistent data in place, and retain the old checkout for rollback. Change the workflow entry, machine-local repository setting and deployment bind mounts together; until the workflow change is committed and activated, do not resume a Runner whose official entry still points to the other checkout. A path/config-only deployment switch reuses existing images and project/data identities; it does not require an image rebuild or volume deletion.

For an already initialized test stack, an operator may configure a bounded existing-Compose service update as the machine-local deploy hook. Verify rendered configuration, project identities, image selection, persistent mounts and mode-specific flags first; retain the normal preflight and recovery checks. Do not rerun account initialization or recursively change live database directory permissions merely to move checkout bind sources. This existing-stack hook is not a first-install or schema-upgrade procedure: changes that need initialization or migrations require their own reviewed deployment plan.

The old fixed-test-requirements file was not a lock: many entries are ranges or unversioned. `fixed-test-requirements.in` preserves that input for review, but bootstrap deliberately does not install its unconstrained additions. Resolve and verify the SDK-only dependency closure against the backend graph before calling the new runtime reproducible. `doctor` checks missing SDK distributions and backend version constraints; it does not certify every native library or network service.

Direct calls to `infra/tools/suite.py` still require the right environment explicitly. Prefer `infra/scripts/run-suite.py`, which selects the existing home environment before importing its dependencies.

## Local data and deployment

Keep config, credentials, private files, browser caches, virtual environments, databases and results outside the product checkout. Copy config examples without overwriting existing settings. `users.yaml`, `models.yaml`, `asset-policy.yaml` and other case-required config remain machine-local and are read through existing helpers.

Keep the test deployment on an isolated host or give it a separate Compose project, network, ports and persistent data directory when sharing a host. The existing Ubuntu test host uses `/home/jason/nexent-test-suite/docker-data/root-dir` for product persistence (verified from the PostgreSQL and Web container mounts); it does not use the developer's normal `nexent-data`. `NEXENT_TEST_HOME` holds test configuration, assets and results, while its `docker-data/root-dir` subtree is the deployed product's persistent data. Do not point destructive/recovery cases at a developer or production stack. Recheck actual mounts and port ownership before cutover; a distinct data path alone does not allow two stacks with the same container names and ports to run concurrently on one host.

Daily build/deploy/preflight hooks belong in machine-local `config/pipeline.yaml`. Each hook is an argv array, not an interpolated shell command. Use only explicit `{python}`, `{repo}`, `{home}`, `{run}` tokens and pass credentials through existing local configuration. No build or deployment is performed unless `daily --execute` is requested. Empty hooks fail closed. Existing deployment scripts, latest image tags and container recreation policy are unchanged.

For Daily hosts with unreliable access to Debian's APT servers, add these arguments to the existing Management and Runtime `docker buildx build` commands in the machine-local build hook or its wrapper:

```text
--build-arg APT_MIRROR=tsinghua-https
--build-arg APT_SECURITY_MIRROR=tsinghua-https
```

`APT_MIRROR` selects the regular Debian archive and `APT_SECURITY_MIRROR` selects the security archive. Both use HTTPS and preserve Debian's APT signing and expiration checks. Each override is optional. Set both to route packages from `trixie-security` and the regular archive through Tsinghua. The existing `--registry mainland` preset keeps its current behavior. Validate the opted-in Management build before deploying the images.

This candidate controller does not fetch Git, enable schedules, migrate databases, switch the running Ubuntu suite, or automatically recover an interrupted destructive test. A pending deployment recovery blocks execution. Those cutover operations require the remaining migration and same-commit validation gates.
