-- Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
-- The host check is advisory. Only the writer holding the lock can select import.
SELECT pg_advisory_xact_lock(hashtext('account-writers'));
\ir inspect_accounts.sql
\ir inspect_account_warnings.sql
WITH inspection AS (SELECT pg_temp.inspect_accounts_with_warnings() AS state)
SELECT (state->>'legacy')::boolean AND NOT (state->>'account_table')::boolean AS import_needed,
       json_build_object('skipped',true,'complete',(state->>'complete')::boolean,
                         'new',NOT (state->>'legacy')::boolean) AS account_result
FROM inspection \gset
\if :import_needed
  CREATE TEMP TABLE account_snapshot (data jsonb NOT NULL) ON COMMIT DROP;
  \copy pg_temp.account_snapshot FROM PROGRAM 'bash "$NEXENT_ACCOUNT_TOOLS/export_accounts.sh"'
  \ir normalize_accounts.sql
\else
  DO $coverage$
  DECLARE account json;
  BEGIN
      FOR account IN SELECT json_array_elements(pg_temp.inspect_accounts_with_warnings()->'account_warnings') LOOP
          RAISE WARNING '[account-migration][warning] Incomplete account coverage %', account;
      END LOOP;
  END
  $coverage$;
\endif
