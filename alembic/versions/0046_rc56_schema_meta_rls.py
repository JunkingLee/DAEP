"""RC56: restrict global bootstrap metadata to the privileged service role."""

from alembic import op

revision = "0046_rc56_schema_meta_rls"
down_revision = "0045_rc55_oidc_state_rls"
branch_labels = None
depends_on = None


def upgrade():
    if op.get_bind().dialect.name != "postgresql":
        return

    # schema_meta stores one-time bootstrap/migration markers and is accessed
    # only while init() runs under the internal-service connection.
    for table, policy in (
        ("schema_meta", "daep_schema_meta_privileged"),
        ("schema_migrations", "daep_schema_migrations_privileged"),
    ):
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(f"DROP POLICY IF EXISTS {policy} ON {table}")
        op.execute(f"""
            CREATE POLICY {policy} ON {table}
            TO daep_privileged_login
            USING (true)
            WITH CHECK (true)
        """)

    # tenants is a global directory, not a tenant-owned row set. Runtime
    # connections may resolve active tenants for pre-auth OIDC callbacks;
    # administrative writes remain privileged-service-only.
    op.execute("ALTER TABLE tenants ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE tenants FORCE ROW LEVEL SECURITY")
    for policy in (
        "daep_tenants_select",
        "daep_tenants_insert",
        "daep_tenants_update",
        "daep_tenants_delete",
    ):
        op.execute(f"DROP POLICY IF EXISTS {policy} ON tenants")
    op.execute("""
        CREATE POLICY daep_tenants_select ON tenants
        FOR SELECT TO daep_runtime, daep_privileged_login
        USING (current_user = 'daep_privileged_login' OR status = 'ACTIVE')
    """)
    op.execute("""
        CREATE POLICY daep_tenants_insert ON tenants
        FOR INSERT TO daep_privileged_login
        WITH CHECK (true)
    """)
    op.execute("""
        CREATE POLICY daep_tenants_update ON tenants
        FOR UPDATE TO daep_privileged_login
        USING (true) WITH CHECK (true)
    """)
    op.execute("""
        CREATE POLICY daep_tenants_delete ON tenants
        FOR DELETE TO daep_privileged_login
        USING (true)
    """)
    op.execute("GRANT SELECT ON tenants TO daep_runtime, daep_privileged_login")
    op.execute("GRANT INSERT, UPDATE, DELETE ON tenants TO daep_privileged_login")



def downgrade():
    # Keep bootstrap metadata isolated on downgrade.
    pass
