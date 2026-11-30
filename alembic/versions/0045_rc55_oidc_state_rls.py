"""RC55: protect the shared pre-authentication OIDC state store with RLS.

OIDC state is deliberately global because login starts before a tenant/member
identity exists. Access is therefore scoped to the application database roles,
not to a tenant GUC; the browser state cookie and one-time state consumption
remain the application-level binding.
"""

from alembic import op

revision = "0045_rc55_oidc_state_rls"
down_revision = "0044_rc54_function_default_acl"
branch_labels = None
depends_on = None


def upgrade():
    if op.get_bind().dialect.name != "postgresql":
        return

    op.execute("ALTER TABLE oidc_states ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE oidc_states FORCE ROW LEVEL SECURITY")
    op.execute("DROP POLICY IF EXISTS daep_oidc_states_runtime ON oidc_states")
    op.execute("""
        CREATE POLICY daep_oidc_states_runtime ON oidc_states
        TO daep_runtime, daep_privileged_login
        USING (true)
        WITH CHECK (true)
    """)


def downgrade():
    # Keep the pre-authentication store protected on downgrade.
    pass
