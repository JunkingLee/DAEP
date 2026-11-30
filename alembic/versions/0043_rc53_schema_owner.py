"""RC53: isolate PostgreSQL object ownership from application login roles."""

from alembic import op

revision = "0043_rc53_schema_owner"
down_revision = "0042_rc52_lifecycle_definer_hardening"
branch_labels = None
depends_on = None


def upgrade():
    if op.get_bind().dialect.name != "postgresql":
        return

    op.execute("""
        DO $$
        BEGIN
            IF NOT EXISTS (
                SELECT 1 FROM pg_roles WHERE rolname = 'daep_schema_owner'
            ) THEN
                CREATE ROLE daep_schema_owner
                    NOLOGIN NOINHERIT NOSUPERUSER NOCREATEDB
                    NOCREATEROLE NOREPLICATION NOBYPASSRLS;
            END IF;
        END $$;
    """)
    op.execute(
        "ALTER ROLE daep_schema_owner NOLOGIN NOINHERIT NOSUPERUSER "
        "NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS"
    )

    # The migration principal must be able to transfer ownership to the
    # dedicated owner role. Membership is removed again after the transfer.
    op.execute("GRANT daep_schema_owner TO CURRENT_USER")

    # Keep migration-time object creation possible without granting CREATE to
    # the application login roles. PUBLIC CREATE is already revoked by RC52.
    op.execute("GRANT CREATE ON SCHEMA public TO CURRENT_USER")

    op.execute("ALTER SCHEMA public OWNER TO daep_schema_owner")

    # Use server-side catalog loops so this migration also supports
    # Alembic's --sql offline generation (MockConnection has no result API).
    op.execute("""
        DO $daep_owner_transfer$
        DECLARE item record;
        BEGIN
            FOR item IN
                SELECT tablename FROM pg_tables WHERE schemaname = 'public'
            LOOP
                EXECUTE format(
                    'ALTER TABLE public.%I OWNER TO daep_schema_owner',
                    item.tablename
                );
            END LOOP;

            FOR item IN
                SELECT sequencename FROM pg_sequences WHERE schemaname = 'public'
            LOOP
                EXECUTE format(
                    'ALTER SEQUENCE public.%I OWNER TO daep_schema_owner',
                    item.sequencename
                );
            END LOOP;
        END $daep_owner_transfer$;
    """)

    op.execute("REVOKE CREATE ON SCHEMA public FROM CURRENT_USER")
    op.execute("REVOKE daep_schema_owner FROM CURRENT_USER")


def downgrade():
    # Ownership isolation is intentionally irreversible. Restoring application
    # login ownership would reintroduce excessive database authority.
    pass
