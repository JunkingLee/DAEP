from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def test_rc23_restore_is_atomic_and_refuses_unsafe_targets():
    script = (ROOT / "scripts" / "restore_postgres.sh").read_text()
    assert 'DAEP_CONFIRM_RESTORE' in script
    assert 'source_db=' in script
    assert '[ "$target" != "$source_db" ]' in script
    assert 'object_count=' in script
    assert 'Target database is not empty' in script
    assert '--single-transaction' in script
    assert '--no-owner' not in script
    assert '--no-privileges' not in script
    assert 'ALTER SCHEMA public OWNER TO daep_schema_owner' in script
    assert 'REVOKE CREATE ON SCHEMA public FROM PUBLIC, daep_runtime, daep_privileged_login' in script
    assert 'DO $' not in script


def test_rc23_compose_verifier_checks_privilege_boundaries():
    script = (ROOT / "scripts" / "verify_production_compose.py").read_text()
    for invariant in (
        'PostgreSQL must not publish host ports',
        'API DATABASE_URL must use daep_runtime',
        'API must never receive bootstrap database credentials',
        'API filesystem must be read-only',
        'API must wait for successful one-shot migrations',
        'API must bind to loopback by default',
    ):
        assert invariant in script


def test_rc9_restore_preserves_security_owners_and_acl_boundaries():
    restore = (ROOT / "scripts" / "restore_postgres.sh").read_text()
    verifier = (ROOT / "scripts" / "verify_restored_postgres.sh").read_text()

    assert "--no-owner" not in restore
    assert "--no-privileges" not in restore
    assert "--single-transaction" in restore
    assert "--exit-on-error" in restore
    assert "DAEP_RESTORE_DATABASE_URL" in restore
    assert "DAEP_SOURCE_DATABASE" in restore
    assert "current_database()" in restore
    # User objects in public must be rejected, but the default public schema itself is allowed.
    assert restore.count("n.nspname NOT IN ('pg_catalog', 'information_schema')") == 3
    assert "n.nspname NOT IN ('pg_catalog', 'information_schema', 'public')" in restore
    assert "ALTER SCHEMA public OWNER TO daep_schema_owner" in restore
    assert "REVOKE CREATE ON SCHEMA public FROM PUBLIC, daep_runtime, daep_privileged_login" in restore
    assert "ALTER TABLE public.%I OWNER TO daep_privileged_login" not in restore
    assert "ALTER SEQUENCE public.%I OWNER TO daep_privileged_login" not in restore
    assert "daep_schema_owner" in verifier
    assert "daep_authenticator" in verifier
    assert "daep_lifecycle_guard" in verifier
    assert "aclexplode" in verifier
    assert "has_schema_privilege('daep_privileged_login','public','CREATE')" in verifier
    assert "has_schema_privilege('daep_runtime','public','CREATE')" in verifier
    assert "row_security=off" in verifier
    assert "search_path=%" in verifier
    assert "acl.privilege_type='CREATE'" in verifier
    assert "has_function_privilege('daep_runtime'" in verifier
    assert "c.relkind IN ('r','p')" in verifier
    assert "c.relname <> 'alembic_version'" in verifier
    assert "NOT c.relforcerowsecurity" in verifier
    assert "SELECT 1 FROM pg_policy pol WHERE pol.polrelid=c.oid" in verifier


def test_rc9_backup_supports_direct_isolated_database_url():
    script = (ROOT / "scripts" / "backup_postgres.sh").read_text()
    assert "DAEP_BACKUP_DATABASE_URL" in script
    assert "pg_dump --format=custom" in script
    assert "pg_dumpall --globals-only" in script
    assert "sha256sum" in script
