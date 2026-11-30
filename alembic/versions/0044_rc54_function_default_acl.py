"""RC54: revoke PUBLIC execution from future migration-created functions."""

from alembic import op

revision = "0044_rc54_function_default_acl"
down_revision = "0043_rc53_schema_owner"
branch_labels = None
depends_on = None


def upgrade():
    if op.get_bind().dialect.name != "postgresql":
        return

    # PostgreSQL grants EXECUTE on newly-created functions to PUBLIC by
    # default. Migrations run as daep_bootstrap in production; tighten that
    # role's global function default so future SECURITY DEFINER helpers do
    # not become public merely by being created.
    op.execute("""
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'daep_bootstrap') THEN
                EXECUTE 'ALTER DEFAULT PRIVILEGES FOR ROLE daep_bootstrap '
                     || 'REVOKE EXECUTE ON FUNCTIONS FROM PUBLIC';
            END IF;
        END
        $$;
    """)


def downgrade():
    # Intentionally retain the restrictive default ACL on downgrade.
    pass
