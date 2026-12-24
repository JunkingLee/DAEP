"""Short-lived, internal-service-only registration rate limit buckets."""
from alembic import op

revision = "0089_intranet_self_registration"
down_revision = "0088_110_manual_artifact_rework"
branch_labels = depends_on = None


def upgrade():
    op.execute("GRANT daep_schema_owner TO CURRENT_USER")
    op.execute("""CREATE TABLE public.self_registration_limits (
        window_start BIGINT NOT NULL,
        scope_key TEXT NOT NULL,
        attempts INTEGER NOT NULL CHECK (attempts > 0),
        PRIMARY KEY(window_start, scope_key)
    )""")
    op.execute("ALTER TABLE public.self_registration_limits ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE public.self_registration_limits FORCE ROW LEVEL SECURITY")
    op.execute("""CREATE POLICY self_registration_service_only ON public.self_registration_limits
        USING (pg_has_role(session_user,'daep_privileged','member'))
        WITH CHECK (pg_has_role(session_user,'daep_privileged','member'))""")
    op.execute("ALTER TABLE public.self_registration_limits OWNER TO daep_schema_owner")
    op.execute("REVOKE ALL ON public.self_registration_limits FROM PUBLIC, daep_runtime")
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON public.self_registration_limits TO daep_privileged_login")
    op.execute("REVOKE daep_schema_owner FROM CURRENT_USER")


def downgrade():
    op.execute("GRANT daep_schema_owner TO CURRENT_USER")
    op.execute("DROP TABLE public.self_registration_limits")
    op.execute("REVOKE daep_schema_owner FROM CURRENT_USER")
