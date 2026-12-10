# SQLite Removal Audit

**Baseline:** `0a29308b9c586704ce635d5d84b3a0b578fb17d7` on `release/1.0.0-rc9`  
**Status:** PostgreSQL is the only supported application runtime database. SQLite is still present as a legacy test backend and has not been fully removed.

## Findings

The audit covered all Python files under `tests/` and the runtime database layer in `app/main.py`.

### Runtime code still coupled to SQLite

- `app/main.py` imports `sqlite3` and retains the `DAEP_TEST_ALLOW_SQLITE` / `DAEP_DB_PATH` connection path.
- `_PGConn.execute()` still translates SQLite syntax (`?`, `INSERT OR IGNORE`, `BEGIN IMMEDIATE`, `PRAGMA table_info`) and maps PostgreSQL integrity errors to `sqlite3.IntegrityError`.
- `init()` still contains a large inline legacy schema and SQLite migration path. PostgreSQL startup also executes part of this bootstrap DDL, so deleting only the SQLite connection branch is not enough.
- Workflow execution/run stores still contain SQLite-only schema creation branches. PostgreSQL schema ownership is already with Alembic; the remaining branch exists for legacy tests.

### Test-suite dependencies

The following test modules contain direct SQLite access or SQLite-specific schema assertions:

| Test module | Remaining dependency |
|---|---|
| `tests/test_api.py` | Main blocker: direct `sqlite3.connect` calls throughout; legacy migration/restore tests; `PRAGMA`, `sqlite_master`, JSON1 queries and SQLite exception assertions |
| `tests/test_cross_tenant_authorization.py` | Direct database inspection and DB-path setup |
| `tests/test_gitlab_evidence.py` | Direct SQLite database access |
| `tests/test_agent_collaboration_schema.py` | SQLite schema/PRAGMA tests |
| `tests/test_agent_execution_grants.py` | SQLite direct DB access |
| `tests/test_agent_management_e2e.py` | SQLite direct DB access and DB-path setup |
| `tests/test_rc22.py` | SQLite direct DB access |
| `tests/test_requirement_analysis_and_workflow_runs.py` | In-memory SQLite schema fixtures |
| `tests/test_workflow_agent_execution_api.py` | SQLite direct DB access |
| `tests/test_workflow_agent_execution_store.py` | In-memory SQLite store/schema tests |
| `tests/test_workflow_run_api.py` | SQLite direct DB access |

`tests/conftest.py` currently sets the SQLite compatibility switch and a shared SQLite DB path for the suite. `tests/test_api.py` also sets those variables itself.

The existing PostgreSQL runtime smoke tests are separate and verify migrated PostgreSQL schema plus a small API persistence path. They do not yet replace the legacy SQLite suite.

## Migration sequence

1. **Separate database test concerns.** Keep pure schema/migration compatibility tests explicitly SQLite-only while migrating application behavior tests to PostgreSQL. Do not make a SQLite test database silently stand in for PostgreSQL behavior.
2. **Create a dedicated PostgreSQL pytest fixture.** Use the CI PostgreSQL service and a dedicated disposable test database. Apply Alembic migrations before tests; use deterministic cleanup/isolation and preserve the privileged-vs-runtime database URL boundary.
3. **Migrate direct DB assertions.** Replace `sqlite3.connect(DAEP_DB_PATH)` in behavior tests with the application connection factory or a PostgreSQL-aware test helper. Convert SQLite JSON1 and catalog queries to PostgreSQL equivalents.
4. **Split legacy database migration tests.** Tests that construct old SQLite files, inspect `sqlite_master`, use `PRAGMA`, or exercise SQLite backup/restore are not PostgreSQL application tests. Replace them with PostgreSQL migration/backup/restore tests where the behavior is still supported; otherwise retire the SQLite-only compatibility test after equivalent coverage exists.
5. **Move store tests to PostgreSQL.** Workflow run, Agent execution, and requirement-analysis store tests should use migrated PostgreSQL tables and verify transaction/tenant semantics there.
6. **Remove SQLite from runtime.** Only after application behavior coverage runs against PostgreSQL: remove `sqlite3`, `DB`, `DAEP_DB_PATH`, `DAEP_TEST_ALLOW_SQLITE`, SQLite connection setup, SQLite SQL translation/error mapping, and SQLite DDL branches in stores.
7. **Enforce the boundary in CI.** Run the complete application test suite against PostgreSQL and add a static guard that rejects SQLite runtime imports/connection fallback. Keep migration/backup regression coverage on PostgreSQL.

## Exit criteria

SQLite is considered removed only when:

- no application runtime path imports or opens SQLite;
- no SQLite test switch or DB-path variable remains;
- no application SQL adapter translates SQLite syntax;
- the complete application behavior suite passes against PostgreSQL;
- PostgreSQL migration, RLS, backup and restore jobs remain green;
- local development documentation describes PostgreSQL as the sole database.

Until all criteria pass, describe SQLite as **legacy test-only compatibility**, not as removed.
