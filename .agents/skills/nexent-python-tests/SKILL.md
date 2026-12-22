---
name: nexent-python-tests
description: Implement and maintain Nexent's traditional Python UT for product changes and bugfixes under test/backend, test/sdk, and test/ext_components. Cover unit behavior, boundaries, errors and regression assertions with isolated pytest tests. Formal D1-D5 assets in test-e2e use nexent-test-assets.
---

# Nexent traditional Python unit tests

Paths below are relative to the repository root.

These tests are a permanently maintained suite kept separate from the requirement-driven D1-D5 system. Historical documents may call it Legacy UT; that does not mean planned removal. Do not assign formal D1-D5 Case IDs to UT, bind it under `test-e2e/cases/`, or count it in the generated functional baseline. Use `nexent-test-assets` for formal Cases.

Isolated validation, arithmetic, local branches and error conversion belong primarily here, including when adding tests after code is already developed. Read existing inputs/assertions before adding another test; reuse adequate coverage or strengthen missing variants in its owning suite. Do not copy/wrap UT as formal D1 solely for a Feature link, Case count or report entry. New formal D1 requires distinct component-contract evidence with real internal collaboration through nexent-test-assets; an API/runtime boundary may legitimately verify the same rule again. Preserve existing D1 rather than bulk deleting or relabeling overlaps. For formal test backfill, use nexent-test-assets' test-backfill mode; UT results remain separate.

For every product-code change, assess applicable unit behavior and document reuse, strengthen, add or a justified non-behavior exemption. New or changed behavior requires success, boundary and error coverage. Bugfixes require a regression assertion that detects the defect; demonstrate failure before the fix where feasible. Existing adequate coverage may be reused without artificial file edits. Derive expected behavior from requirements/contracts, not merely the implementation. Relevant local UT verification is mandatory before a product-code PR; CI independently runs its configured UT set. Failures, collection errors and unavailable execution are not passes. UT does not replace required component/API/runtime/journey/risk acceptance.

1. Identify the unit and behavior. Inspect neighboring tests, `test/conftest.py`, and `test/pytest.ini` before changing fixture/import setup.
2. Use pytest exclusively, pytest assertions, fixtures, and `pytest-mock`. Files/functions start with `test_`; test classes start with `Test`. Keep files below 500 lines or split by feature using `test_<module>_<feature>.py`; split package directories include `__init__.py`.
3. Import the unit and necessary test helpers. Mock collaborators rather than exercising external interfaces/clients/services. Patch the fully qualified lookup site determined from actual imports, not the dependency's definition module.

For example, if `backend.services.example_service` imports `fetch` using `from provider import fetch`, patch `backend.services.example_service.fetch`. If the runtime loads the module as `services.example_service`, use that actual path. Do not copy an unrelated service path from an example.

4. Isolate external I/O and APIs. Reset mutable state with fixtures; use `autouse=True` when every test in a scope requires it. Do not mock away the behavior being asserted.
5. Cover changed success/error flows and boundaries with specific observable assertions. Use `side_effect` for collaborator errors, `@pytest.mark.parametrize` for variants, and `@pytest.mark.asyncio` for async tests. Async collaborators need awaitable mocks.
6. Order imports as standard library, third-party, then project; write comments/docstrings in English.
7. Run narrow tests from the root with a working backend environment, such as `pytest test/backend/apps/test_agent_app.py -v`. Broaden when needed; `python test/run_all_test.py` is the existing broad runner.

Report commands, selected tests, results, reuse rationale and environment blockers in the change's verification record, separately from formal Case IDs. Do not recreate the complete historical suite for each change. Python coverage uses backend/sdk; frontend coverage remains separate. Do not impose a new threshold or edit CI from this skill without authorization. Unit-test isolation does not replace live-service functional checks or real-model acceptance.

## File ownership and duplicate checks

- Place each test under its owning module in the traditional roots. Use `test/backend/gateway/`, `test/backend/management/`, `test/backend/runtime/`, `test/backend/ops/`, or `test/backend/data_process/` for the corresponding backend modules. Mirror the module's API, service or data-access layout where useful. Keep SDK tests in `test/sdk/` and external-component tests in their registered suite. The CI job for a module automatically discovers new `test_*.py` files under its registered directories.
- For a new business module, add its first tests under `test/backend/<module>/` and register that directory with a new module name under `modules` in `test/ut_modules.json` in the same change. The CI matrix creates the new job automatically. Add a `source_paths` rule when the module has a clear source boundary, listing all jobs that exercise those sources, including cross-module and historical suites. Unmapped and shared changes run the full suite. Run `python test/run_all_test.py --list-modules` to check registration. Every discovered file must match exactly one job. Old layer-based paths are registered for existing suites. Use the owning module's directory for new files.
- Put inputs that exercise the same behavior and use the same setup in one parametrized test with meaningful IDs. Different inputs should change an observable outcome, exercise a distinct boundary, or cover a known regression. Name the case after what its assertions prove.
- Search neighboring modules before adding or carrying over a case. When removing a duplicate, identify the surviving check and compare fixtures, inputs and assertions. Preserve API response and service-side behavior checks when they prove different contracts. Fold unique cases from a coverage-only file into the suite that owns the behavior.
- Check for repeated function and class names within the same Python scope before deleting or merging cases. Python keeps the last definition, so pytest collection alone cannot reveal a hidden earlier test. Recover unique boundaries or collaborator assertions from hidden definitions and verify the resulting selectors. Keep parametrized async tests as native pytest functions or methods.

## Shared process admission

- Use fixture-scoped monkeypatching for environment, caches, imports and clocks. Clean up mutable state after each test. Use temporary paths for file writes and event synchronization or controlled clocks for time-dependent behavior. Keep test modules independently collectable and import helpers from support modules rather than from other test files.
- Prefer importing the actual unit through a lightweight boundary when its package initializer pulls in collaborators outside the unit's contract. Keep real import and service-startup checks in their owning suite. Files that need a fresh process for global module stubs, singleton initialization, or order-sensitive imports can use the runner's default per-file isolation.
- Append an explicit group of two to eight filenames from one job under their owning directory in `test/ut_batches.json` only after running those exact files both separately and together. Compare collected IDs, passed and skipped outcomes, and covered lines and branches. Use a different order when checking suspected process state leaks. Review neighboring groups whenever changing the manifest or fixture scope.
- Use `NEXENT_PYTEST_TARGETS` to restrict the runner to the same files for both verification runs. Compare `NEXENT_PYTEST_BATCHES=0` with `NEXENT_PYTEST_BATCHES=1`. Save the first run's coverage data before starting the second, since the runner replaces it. Keep the resulting evidence in the task's verification record.

## Module CI verification

PR CI selects logical modules using `test/ut_modules.json`. A changed Python test file selects its owning module, and a mapped source path selects all modules listed for that directory. Shared code, fixtures, UT configuration, and paths with uncertain ownership trigger the full suite. Changes limited to browser component test scripts or unrelated workflow files can skip Python UT. Pushes to `develop`, release and hotfix run the full suite.

One self-hosted job sets up dependencies and runs the selected modules. Within each module, the runner uses per-file isolation or approved batches. Use `python test/run_all_test.py --module gateway --module-output <artifact-directory>` to run a complete module locally and save its receipt. The aggregate `test` job checks each planned module against its exact file list and publishes one combined branch-coverage report to Codecov. For a selected run, the planner includes every module whose exact base snapshot covers a changed file. Fresh coverage replaces those modules' baseline data. Without a complete usable snapshot, PR CI runs the full suite. Target-branch runs publish the next baseline. The test check enforces at least 90% patch coverage and no drop in affected source modules.

**Re-run failed jobs** repeats the entire selected module set if the self-hosted job failed. Retrying only the aggregate can reuse the existing bundle. Inspect the underlying failure before retrying a failed assertion or expanding a batch.
