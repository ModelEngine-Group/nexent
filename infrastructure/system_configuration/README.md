# System configuration

Shared configuration package for settings an operations administrator edits on the system configuration page. Ops owns the administrative API in `backend/ops/api/`; this package owns the frozen catalog, the single key-value table access, the process-local snapshot and the one-time upgrade import. Every consumer process imports this one implementation instead of copying SQL or a refresh loop.

The current catalog contains 42 hot-updatable keys. Most are consumed only by management; the shared batch also includes values read by both management and runtime. Before adding a key, trace the actual process boundary rather than inferring it from package location.

| File | Responsibility |
| --- | --- |
| `catalog.py` | `DEFAULT_CATALOG` definitions, per-key and whole-snapshot validation, immutable snapshots |
| `models.py` | `SystemConfiguration` table model for `nexent.sys_configuration_t` |
| `database.py` | Configuration database sessions and connection/statement/lock timeouts |
| `repository.py` | Transactional batch save under `CONFIGURATION_LOCK_NAME` |
| `runtime.py` | Redis notification, bounded database reconciliation, `get_config_snapshot()` |
| `env_import.py` | One-time upgrade import of values the environment already changed |

## Adding a batch of managed parameters

A batch that moves environment variables into the page updates all eight places below in the same change. Missing an import or seed entry silently drops the values the operator already changed in `.env` before the upgrade.

1. `catalog.py` — append the `ConfigurationDefinition` entries to `DEFAULT_CATALOG`. This is the single source of types, ranges and defaults.
2. `env_import.py` — append the same keys to `ENV_IMPORT_KEYS`. That list is the upgrade-import scope; a key outside it never reads `.env`.
3. `deploy/env/.env.example` — remove the keys moved by this batch. New installs take the catalog default, and existing `.env` values are still imported once through `ENV_IMPORT_KEYS`.
4. `deploy/sql/migrations/` — add a new versioned migration that seeds the new keys with `INSERT ... SELECT ... WHERE NOT EXISTS (active row)`. Never edit an already merged migration. The seed is the only initial value when the import fails.
5. `frontend/public/locales/{zh,en}/common.json` — add `systemConfig.param.<KEY>.label` and `.desc`, plus any new unit or effect key. These are flat dotted keys, not nested objects.
6. Consumers — replace `contracts.constants.environment` imports and `os.getenv` reads with `get_config_snapshot().get("<KEY>")`. A value cached in a derived object or a constructor default needs a rebuild or value-keyed cache on snapshot change, not just a new getter.
7. `test/backend/configuration/test_catalog.py` — update the frozen `EXPECTED_DEFAULTS` and the key-count assertion. `test/backend/configuration/test_env_import.py` and `test-e2e/cases/SYS-CONFIG-ENV-IMPORT-D3-001/` assert that the import list equals the catalog, so a key added to only one of them fails there.
8. The batch's own spec, unit tests and D3 case.

Adding a key to `ENV_IMPORT_KEYS` without adding it to the catalog aborts the whole import: the default lookup raises `KeyError`, the command catches it, and every key falls back to the SQL seed. The catalog and the list must move together.

## Upgrade import invariants

- The import runs before `run-sql-migrations.sh` in `deploy/common/start-backend.sh`, so the seed's `WHERE NOT EXISTS` skips the rows it already wrote. Do not move it after the migrations.
- Idempotency is the row's own timestamps. Only an untouched seed row (`updated_by` is `system` or empty, and `update_time == create_time`) is written, and the write makes `update_time` strictly later than `create_time`. Do not add a per-key marker column or table.
- Removing a migrated key from `deploy/env/.env.example` does not delete it from an existing `.env`: the deployment merge only appends missing template assignments, so the one-time import still reads the operator's value.
- A value already saved on the page always wins, a soft-deleted key is never revived, and a key imported once is never read again. Later `.env` edits have no effect.
- An unset, blank or invalid `.env` value falls back to the catalog default. An invalid value warns for its own key only, without echoing the raw value, and never rejects the batch.
- Import failure must never block startup: the transaction rolls back, the command exits successfully, the launcher tolerates it, and the next start retries.
- Retiring a key means soft-deleting its row in a new migration and removing it from both `DEFAULT_CATALOG` and `ENV_IMPORT_KEYS`.

## Verification

```bash
backend/.venv/bin/pytest test/backend/configuration/ -q
backend/.venv/bin/python test-e2e/infra/tools/run_cases.py SYS-CONFIG-ENV-IMPORT-D3-001
```

Run the traditional unit tests and the formal case in separate pytest invocations. Collecting them together collides on the module name `test` and produces a collection error instead of a real result. The D3 case needs a real PostgreSQL through `NEXENT_SYSTEM_CONFIG_TEST_DATABASE_URL`; its managed key set is read from `ENV_IMPORT_KEYS`, so a new batch is covered without editing the case.

## Known guard gaps

- `test/backend/configuration/test_migration.py` locates a later migration by a unique new key and compares its seeds with the catalog. Real PostgreSQL idempotency and overwrite protection still require `RUN_POSTGRES_INTEGRATION=1` and a local test database.
- No test asserts that a catalog key has its i18n entries. The ops payload only echoes `label_key` and `description_key`, so a missing translation surfaces as a raw key in the page.
