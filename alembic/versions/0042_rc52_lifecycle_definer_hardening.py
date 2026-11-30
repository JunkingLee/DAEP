"""RC52: isolate project lifecycle SECURITY DEFINER functions."""

from alembic import op

revision = "0042_rc52_lifecycle_definer_hardening"
down_revision = "0041_rc51_member_password_status"
branch_labels = None
depends_on = None


def upgrade():
    if op.get_bind().dialect.name != "postgresql":
        return

    # Lifecycle authorization is deliberately separate from credential lookup.
    # This NOLOGIN role can bypass RLS only to inspect project membership.
    op.execute("""
        DO $$
        BEGIN
            IF NOT EXISTS (
                SELECT 1 FROM pg_roles WHERE rolname = 'daep_lifecycle_guard'
            ) THEN
                CREATE ROLE daep_lifecycle_guard
                    NOLOGIN NOINHERIT NOSUPERUSER NOCREATEDB
                    NOCREATEROLE NOREPLICATION BYPASSRLS;
            END IF;
        END $$;
    """)
    op.execute("ALTER ROLE daep_lifecycle_guard NOLOGIN NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION BYPASSRLS")
    op.execute("""
        DO $$
        DECLARE membership record;
        BEGIN
            FOR membership IN
                SELECT parent.rolname
                FROM pg_auth_members m
                JOIN pg_roles parent ON parent.oid = m.roleid
                WHERE m.member = 'daep_lifecycle_guard'::regrole
            LOOP
                EXECUTE format('REVOKE %I FROM daep_lifecycle_guard', membership.rolname);
            END LOOP;

            FOR membership IN
                SELECT child.rolname
                FROM pg_auth_members m
                JOIN pg_roles child ON child.oid = m.member
                WHERE m.roleid = 'daep_lifecycle_guard'::regrole
            LOOP
                EXECUTE format('REVOKE daep_lifecycle_guard FROM %I', membership.rolname);
            END LOOP;
        END $$;
    """)
    op.execute("GRANT USAGE ON SCHEMA public TO daep_lifecycle_guard")
    # Prevent object shadowing in the fixed SECURITY DEFINER search_path.
    op.execute("REVOKE CREATE ON SCHEMA public FROM PUBLIC, daep_runtime, daep_privileged_login, daep_privileged")
    op.execute("GRANT CREATE ON SCHEMA public TO daep_lifecycle_guard")
    op.execute("REVOKE ALL ON ALL TABLES IN SCHEMA public FROM daep_lifecycle_guard")
    op.execute("GRANT SELECT ON TABLE public.project_members TO daep_lifecycle_guard")

    # PostgreSQL requires the migration principal to be a member of the new
    # owner role while changing function ownership.
    op.execute("GRANT daep_lifecycle_guard TO CURRENT_USER")

    for signature in (
        "public.daep_project_owner(text)",
        "public.daep_project_manager_or_owner(text)",
        "public.daep_enforce_project_lifecycle_owner()",
    ):
        op.execute(f"ALTER FUNCTION {signature} OWNER TO daep_lifecycle_guard")
        op.execute(f"ALTER FUNCTION {signature} SET search_path TO pg_catalog, public")
        op.execute(f"ALTER FUNCTION {signature} SET row_security TO off")
        op.execute(f"REVOKE ALL ON FUNCTION {signature} FROM PUBLIC")

    # The row-policy predicate is invoked by application SQL. The manager
    # predicate is only an internal helper of the definer trigger function.
    op.execute("""
        GRANT EXECUTE ON FUNCTION public.daep_project_owner(text)
        TO daep_runtime, daep_privileged_login
    """)
    op.execute("""
        GRANT EXECUTE ON FUNCTION public.daep_project_manager_or_owner(text)
        TO daep_lifecycle_guard
    """)

    op.execute("REVOKE CREATE ON SCHEMA public FROM daep_lifecycle_guard")
    op.execute("REVOKE daep_lifecycle_guard FROM CURRENT_USER")


def downgrade():
    # Keep the hardened ownership and ACL contract on downgrade.
    pass
