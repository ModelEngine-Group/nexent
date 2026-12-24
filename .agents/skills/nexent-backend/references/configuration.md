# Backend and SDK configuration

Applies to backend/SDK Python configuration changes.

- Define backend application environment reads and defaults in `backend/contracts/constants/environment.py`. The standalone Gateway reads its injected environment through `backend/gateway/utils/configuration.py` and does not load `.env` files.
- Backend apps and services import values from `contracts.constants.environment` or accept explicit parameters. Apps pass configuration through to services.
- SDK code accepts configuration through constructor/function parameters. Do not add environment reads or `from_env()` methods.
- Update `deploy/env/.env.example` or the relevant component's tracked example when adding/changing a variable. Do not overwrite local `.env` files.
- Update affected constructors/callers to pass values to the SDK. Remove superseded direct reads within the changed path.
- For Ops-managed configuration, locate the administrative API in `backend/ops/api/` and the persisted catalog and process-local snapshots in `infrastructure/system_configuration/`. Use the existing snapshot and refresh path for settings that update at runtime.
- When moving environment variables into the Ops-managed page, keep `ENV_IMPORT_KEYS` in `infrastructure/system_configuration/env_import.py` equal to the managed catalog, and remove the migrated keys from `deploy/env/.env.example`. A key missing from `ENV_IMPORT_KEYS` loses the operator's `.env` value on upgrade; leaving it in `.env.example` keeps asking new installs to edit `.env` for a page-managed setting.
- The upgrade import runs before the SQL migrations in `deploy/common/start-backend.sh` and is idempotent through the row's own timestamps. Do not reorder it, and do not add a per-key marker column or table.
- Retire a managed key by soft-deleting its row in a new migration and removing it from both the catalog and `ENV_IMPORT_KEYS`.
- For the full cross-layer batch procedure, including migrations, translations, consumers and tests, read `infrastructure/system_configuration/README.md`.
