"""RC50: enforce least-privilege PostgreSQL role attributes."""

from alembic import op

revision = "0040_rc50_role_attribute_hardening"
down_revision = "0039_rc49_auth_function_acl"
branch_labels = None
depends_on = None


def upgrade():
    if op.get_bind().dialect.name != "postgresql":
        return

    # Authentication helpers require BYPASSRLS, but the owner must never be
    # usable as a login or inherit unrelated privileges.
    op.execute("ALTER ROLE daep_authenticator NOLOGIN NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION BYPASSRLS")
    op.execute("ALTER ROLE daep_privileged NOLOGIN NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS")

    # Runtime and privileged connection identities must not themselves bypass
    # RLS. Privileged access is mediated only by membership in daep_privileged.
    op.execute("""
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'daep_runtime') THEN
                ALTER ROLE daep_runtime LOGIN NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
            END IF;
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'daep_privileged_login') THEN
                ALTER ROLE daep_privileged_login LOGIN NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
                GRANT daep_privileged TO daep_privileged_login;
            END IF;
        END $$;
    """)

    # Keep the authentication owner limited to the credential lookup tables.
    op.execute("REVOKE CREATE ON SCHEMA public FROM daep_authenticator")
    op.execute("REVOKE ALL ON ALL TABLES IN SCHEMA public FROM daep_authenticator")
    op.execute("GRANT SELECT ON TABLE members, agents, agent_tokens TO daep_authenticator")


def downgrade():
    # Security hardening is intentionally irreversible: relaxing database
    # role attributes during downgrade would reintroduce privilege escalation.
    pass
