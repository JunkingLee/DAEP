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
    op.execute("ALTER TABLE schema_meta ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE schema_meta FORCE ROW LEVEL SECURITY")
    op.execute("DROP POLICY IF EXISTS daep_schema_meta_privileged ON schema_meta")
    op.execute("""
        CREATE POLICY daep_schema_meta_privileged ON schema_meta
        TO daep_privileged_login
        USING (true)
        WITH CHECK (true)
    """)


def downgrade():
    # Keep bootstrap metadata isolated on downgrade.
    pass
