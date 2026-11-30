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


def downgrade():
    # Keep bootstrap metadata isolated on downgrade.
    pass
