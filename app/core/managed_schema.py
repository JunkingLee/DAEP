"""Read-only verification for production instances whose migration job owns DDL."""
from contextlib import contextmanager
from pathlib import Path

from alembic.script import ScriptDirectory

from app.core.database.context import _admin_ctx, _service_ctx, _tenant_ctx


_REQUIRED_TABLES = {
    "tenants", "members", "schema_meta", "schema_migrations", "projects",
    "project_members", "requirements", "tasks", "assignments", "dependencies",
    "artifacts", "artifact_versions", "events", "outbox", "messages", "agents",
    "agent_project_bindings", "agent_task_grants", "task_delegations", "task_work_packages",
    "workflow_templates", "workflow_versions", "workflow_runs", "workflow_step_instances",
    "requirement_intakes", "requirement_analyses", "requirement_analysis_reviews",
    "requirement_analysis_links", "artifact_manual_reworks", "self_registration_limits",
}


class ManagedSchemaError(RuntimeError):
    pass


def _require(condition, message):
    if not condition:
        raise ManagedSchemaError(message)


@contextmanager
def _read_only(conn, *, privileged=False):
    # The normal connection initializer establishes session-local contexts.
    # Commit that setup, then make every validation statement physically read-only.
    admin_reset = _admin_ctx.set(False)
    service_reset = _service_ctx.set(privileged)
    tenant_reset = _tenant_ctx.set("tenant-default")
    try:
        with conn() as c:
            c.commit()
            c.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            yield c
    finally:
        _tenant_ctx.reset(tenant_reset)
        _service_ctx.reset(service_reset)
        _admin_ctx.reset(admin_reset)


def _database_identity(c, expected_role, privileged):
    row = c.execute("""SELECT current_database() AS database_name,
        inet_server_addr()::text AS server_address, inet_server_port() AS server_port,
        session_user AS login_role, rolsuper, rolbypassrls, rolcanlogin,
        rolcreatedb, rolcreaterole, rolreplication,
        pg_has_role(session_user,'daep_schema_owner','member') AS schema_owner_member,
        pg_has_role(session_user,'daep_privileged','member') AS internal_service,
        has_schema_privilege(session_user,'public','CREATE') AS schema_create
        FROM pg_roles WHERE rolname=session_user""").fetchone()
    _require(row and row["login_role"] == expected_role and row["rolcanlogin"]
             and not row["rolsuper"] and not row["rolbypassrls"] and not row["schema_create"]
             and not row["rolcreatedb"] and not row["rolcreaterole"] and not row["rolreplication"]
             and not row["schema_owner_member"]
             and row["internal_service"] == privileged,
             "Production database login/role ACL does not match the migration-finalized contract")
    _require(row["database_name"] and row["server_address"] and row["server_port"],
             "Production managed schema requires verifiable TCP database connections")
    return (row["database_name"], row["server_address"], row["server_port"])


def _check_revision(c, expected):
    actual = [row["version_num"] for row in c.execute("SELECT version_num FROM public.alembic_version").fetchall()]
    _require(len(actual) == 1 and actual[0] == expected,
             "Production database migration revision does not match this build; run the migration job")


def verify_managed_schema(conn, admin_token):
    """Never mutate schema, account credentials or legacy records on API startup."""
    _require(isinstance(admin_token, str) and len(admin_token) >= 32 and admin_token != "change-me-before-use",
             "Set a unique DAEP_ADMIN_TOKEN of at least 32 characters before starting DAEP")
    try:
        # Resolve the bundled migration directory relative to source, not cwd.
        # Dockerfile already copies these reviewed migration assets to /app/alembic.
        migration_dir = Path(__file__).resolve().parents[2] / "alembic"
        heads = ScriptDirectory(str(migration_dir)).get_heads()
        _require(len(heads) == 1, "Application build has no single migration head")
        expected = heads[0]
        with _read_only(conn) as c:
            runtime_db = _database_identity(c, "daep_runtime", False)
            _check_revision(c, expected)
            rows = c.execute("""SELECT cl.relname,cl.relrowsecurity,cl.relforcerowsecurity
                FROM pg_class cl JOIN pg_namespace ns ON ns.oid=cl.relnamespace
                WHERE ns.nspname='public' AND cl.relkind IN ('r','p')
                AND cl.relname=ANY(?)""", (sorted(_REQUIRED_TABLES),)).fetchall()
            _require({row["relname"] for row in rows} == _REQUIRED_TABLES
                     and all(row["relrowsecurity"] and row["relforcerowsecurity"] for row in rows),
                     "Production required schema or forced row-level isolation is missing")
            _require(c.execute("""SELECT has_function_privilege(
                    session_user,'public.daep_authenticate_member(text,text)','EXECUTE') AS allowed""").fetchone()["allowed"],
                     "Production member authentication ACL is missing")
            _require(not c.execute("""SELECT has_table_privilege(session_user,
                'public.self_registration_limits','SELECT,INSERT,UPDATE,DELETE') AS allowed""").fetchone()["allowed"],
                     "Production runtime must not access registration rate-limit records")
            tenant = c.execute("SELECT status FROM public.tenants WHERE id='tenant-default'").fetchone()
            _require(tenant and tenant["status"] == "ACTIVE", "Production default tenant seed is missing or inactive")
            admin = c.execute("""SELECT id,role,tenant_id,username,
                token ~ '^[0-9a-f]{64}$' AS token_is_digest,
                password_hash IS NULL OR password_hash='' OR
                    password_hash LIKE 'pbkdf2_sha256$%' AS password_hash_shape
                FROM public.members WHERE id='member-admin'""").fetchone()
            _require(admin and admin["role"] == "admin" and admin["tenant_id"] == "tenant-default"
                     and admin["username"] and admin["token_is_digest"] and admin["password_hash_shape"],
                     "Production built-in administrator seed is missing or invalid")
            # Do not compare with the bootstrap token: a legitimate password
            # login rotates it and logout/reset may revoke it. Do not reset it.
        with _read_only(conn, privileged=True) as c:
            _require(_database_identity(c, "daep_privileged_login", True) == runtime_db,
                     "Production database login connections target different databases")
            _check_revision(c, expected)
            marker = c.execute("SELECT value FROM public.schema_meta WHERE key='member_token_sha256_v1'").fetchone()
            _require(marker and marker["value"] == "1", "Production bootstrap credential-digest marker is missing")
            migrations = {row["version"] for row in c.execute(
                "SELECT version FROM public.schema_migrations WHERE version=ANY(?)",
                (["0005-rc5-baseline","0006-tenant-indexes-oidc-state","0007-platform-admin-boundary"],)).fetchall()}
            _require(migrations == {"0005-rc5-baseline","0006-tenant-indexes-oidc-state","0007-platform-admin-boundary"},
                     "Production bootstrap schema ledger is incomplete")
            _require(c.execute("""SELECT bool_and(has_table_privilege(session_user,
                'public.self_registration_limits',p)) AS allowed
                FROM unnest(ARRAY['SELECT','INSERT','UPDATE','DELETE']) AS x(p)""").fetchone()["allowed"],
                     "Production registration service ACL is incomplete")
    except ManagedSchemaError:
        raise
    except Exception:
        # DB/driver errors may mention details of deployment connections.
        # Refuse startup with a safe, actionable message instead.
        raise ManagedSchemaError("Production schema verification failed; run migration/ACL setup and check database connections") from None
