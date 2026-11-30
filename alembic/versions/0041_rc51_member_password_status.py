"""RC51: enforce password activation during PostgreSQL member authentication."""

from alembic import op

revision = "0041_rc51_member_password_status"
down_revision = "0040_rc50_role_attribute_hardening"
branch_labels = None
depends_on = None


def upgrade():
    if op.get_bind().dialect.name != "postgresql":
        return

    # Keep the result shape consumed by actor() while matching the SQLite
    # authentication contract: disabled-password accounts cannot authenticate.
    op.execute("""
        CREATE OR REPLACE FUNCTION public.daep_authenticate_member(
            p_token_hash text,
            p_now text
        )
        RETURNS SETOF public.members
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = pg_catalog, public
        SET row_security = off
        AS $$
            SELECT m.*
            FROM public.members AS m
            WHERE m.token = p_token_hash
              AND m.token_status = 'ACTIVE'
              AND m.password_status = 'ACTIVE'
              AND (m.token_expires_at IS NULL OR m.token_expires_at > p_now)
            LIMIT 1
        $$
    """)
    op.execute(
        "ALTER FUNCTION public.daep_authenticate_member(text,text) "
        "OWNER TO daep_authenticator"
    )
    op.execute(
        "REVOKE EXECUTE ON FUNCTION public.daep_authenticate_member(text,text) FROM PUBLIC"
    )
    op.execute(
        "GRANT EXECUTE ON FUNCTION public.daep_authenticate_member(text,text) "
        "TO daep_runtime, daep_privileged_login"
    )


def downgrade():
    # Fail closed: retain the stricter password-status check on downgrade.
    pass
