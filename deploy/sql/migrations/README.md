# SQL Migration Layout

Nexent keeps deployment SQL in versioned migration files under this directory.
The migration runner uses the SQL file name as the migration ID and stores the
current file checksum in `nexent.schema_migrations`.

Execution rules:

- Files are discovered with `*.sql` and sorted by version-aware filename order.
- A file with no migration record is executed and recorded as `applied`.
- A file with the same recorded checksum is skipped.
- A file with a different recorded checksum is executed again, then its checksum,
  execution time, app version, and source file are updated.

Cascading re-apply:

- When any file is re-applied because its checksum changed, the runner marks
  every subsequent file (including the changed one) as "dirty" for the rest of
  that session, regardless of whether their own checksums still match. This is
  necessary because a destructive statement earlier in the chain (for example
  `DROP COLUMN`) may have rolled the schema back to a state a later file was
  compensating against; skipping that later file would leave the database in
  an inconsistent state. The cascade is one-way: once tripped, it stays
  tripped until the end of the deployment. A subsequent deployment with no
  changed files starts with a clean cascade flag.
- Deployment bootstrap runs `deploy/sql/init.sql` before the version migrations.
  For legacy Supabase upgrades the Management worker runs this plan and imports
  accounts at sections 001 through 010 of the v2.9.0 bundle. Earlier migrations
  still have access to the original membership fields. The execution copy
  preserves the order and the ledger uses the original bundle checksum.
  Workbench bootstrap checks the init and version checksums under the migration
  lock. When they are current it skips the SQL plan. Otherwise it runs init
  and the applicable version migrations. Config and Runtime wait for completion.
  The init file does not participate in the cascade. Keep its statements idempotent.

Keep migration SQL idempotent because changing an existing file causes it to run
again. Use patterns such as `CREATE TABLE IF NOT EXISTS`, `ALTER TABLE ... ADD
COLUMN IF NOT EXISTS`, and conflict-safe inserts where possible.

`deploy/sql/init.sql` is the initial baseline before these incremental files.

Historical migrations through v2.4.0 are consolidated by minor version in
`v2.2_merged_migrations.sql`, `v2.3_merged_migrations.sql`, and
`v2.4_merged_migrations.sql`, and migrations since v2.4.0 are consolidated in
`v2.5.0_merged_migrations.sql`, `v2.6.0_merged_migrations.sql` (which merges
all migrations applied after the v2.5.1 release, through v2.6.0),
`v2.7.0_merged_migrations.sql` (which merges all migrations applied after
the v2.6.1 release, through v2.7.0), `v2.8.0_merged_migrations.sql`
(which merges every migration file still loose after the v2.7.0 release), and
`v2.9.0_merged_migrations.sql` (which merges every migration file still loose
after the v2.8.5 release, through `v2.9.0_018_runtime_fixed_replicas.sql`, plus
the released `v2.8.0_001_a2a_ssl_verify.sql` and
`v2.8.3_001_fix_agent_ingroup_permission.sql` hotfixes, in `sort -V` deployment
order). Environments that already applied those two hotfixes replay their
idempotent sections once inside the bundle; the statements are guarded and
safe to re-run.

`v2.10.0_merged_migrations.sql` consolidates the 54 main-database migrations
left separate after the v2.9.0 bundle, including the later v2.9.0 knowledge
migrations, v2.9.1 and v2.9.2 migrations, and
`v2.10_021_tool_display_text.sql` followed by
`v2.10_022_tool_description_i18n.sql`. Both are embedded source sections of the
v2.10.0 bundle; they are not separate migrations to run alongside it. The final
section moves localized descriptions to the tool catalog and retires the old
display-text table, in the original deployment order. All 54 standalone source files are
removed from this directory. Their names in the bundle identify the original
sources, not additional files required for deployment.

The business SQL statements and the version-aware relative order of the 54
included sources are preserved, with original filenames and SHA-256 checksums
recorded at each section. Repeated leading copyright lines are
omitted. The `\ir v2.9.1_004_review_preflight.sql` directive in the resource
review submission migration is expanded into the original referenced SQL at
that exact position, between explicit include markers. This preserves the
transaction, repository locks, import flag and execution order while removing
the dependency on the deleted source file. Source SHA-256 values identify the
original files before this expansion. Removing the superseded source files
avoids scheduling both the standalone migrations and their consolidated bundle.
The review preflight ledger predicates additionally accept completed v2.10.0
bundle receipts and logical stage markers while retaining all legacy migration
IDs and applied/baselined status checks. `__once_obsolete_skill_listings_retired_v1`
is recorded after the retirement statements finish; `__once_resource_review_import_v1`
is recorded inside the review-import transaction before its commit. These markers
allow retries after a later section fails, before the whole bundle receives its
receipt, and preserve already settled review decisions. A failed review import
rolls its completion marker back with its review rows. Neither marker creates
historical source-file receipts. These ledger-only compatibility additions are
the other exception to retaining source statements verbatim; the source hashes
continue to identify the original files.

Earlier release bundles, initialization SQL and the separate
Ops migration directory remain unchanged.

An existing installation applies the new v2.10.0 bundle once, even if it already
recorded some or all of the individual source migrations. Historical ledger
entries remain intact; the new bundle has its own migration ID and checksum.
An unchanged subsequent deployment skips the bundle under the existing runner
rules. The runner still renders the legacy permission seed guard inside the
bundle, preserving its historical ledger checks. Supabase review preflight
extracts only its original read-only source section from the new bundle.

Migrations added after this v2.10.0 consolidation remain separate until a later
release consolidation. This does not refer to the 54 sources already embedded
in the v2.10.0 bundle, including `v2.10_021_tool_display_text.sql`.

For the v2.9.0 release, the resource denylist section in
`v2.9.0_merged_migrations.sql` follows the runtime replica and system configuration
table definitions. The local session table and its audit fields are created
together after the MCP SSL section. The application writes UTC values to the
session timestamp columns.

The remote MCP per-server TLS verification switch (`ssl_verify` on
`nexent.mcp_record_t`) is embedded in
`v2.9.0_merged_migrations.sql`, after the resource denylist section. It has no
separate migration file; environments that already applied the pre-fold bundle
replay the idempotent sections once.

The trajectory execution summaries, statistics snapshots, historical
conversation placeholders, and OPS/SU menu grants are consolidated as the
`v2.9.0_011_trajectory.sql` section of `v2.9.0_merged_migrations.sql`. That
section runs after the `v2.9.0_010_account_and_ops_roles.sql` section, which
synchronizes the role permission sequence. It is safe to apply after the
earlier separate trajectory migrations or to run again.

A filename prefix records the release the migration targets when it is written,
not the develop version at that moment, so repeated prefixes and skipped
versions do occur. Deployment order comes only from `sort -V` over the file
names; never infer it from the authored sequence.

Important: do NOT modify a `*_merged_migrations.sql` file after it has been
deployed. Because it bundles many historical migrations, even a comment-only
edit will trip the cascade and re-execute every subsequent file, which can
take a long time on large merges. Use a new versioned file (for example
`v2.6.0_xxxx_*.sql`) for any change after the merge.

`v2.7.1_005_remove_agent_prompt_templates.sql` removes the retired private Agent prompt-template table and Agent binding columns. Historical initialization and merged migrations remain unchanged. Prompt generation uses bundled SDK defaults after this migration.

The unified Agent prompt migrations are included in `v2.8.0_merged_migrations.sql` in this order: Agent section consolidation, frozen marketplace JSON consolidation, and physical `duty_prompt` to `prompt` rename. Each section is included once, with no separate migration files. The historical `v2.7.0_merged_migrations.sql` remains unchanged.

For a legacy Supabase database, use the deployment wrapper described in the
[account migration runbook](../tools/supabase_to_postgres/README.md). It prepares
the source before running application SQL and imports credentials during the
v2.9.0 migration. Running the account sections separately on v2.4.0 would drop
the membership email column before the v2.5.0 index uses it.
