"""RC87: retain sampled Worker heartbeat history for observability."""
from alembic import op

revision = "0074_rc87_workflow_worker_heartbeat_history"
down_revision = "0073_rc86_workflow_lease_recovery"
branch_labels = None
depends_on = None


def upgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("GRANT daep_schema_owner TO CURRENT_USER")
    op.execute("""
        CREATE TABLE IF NOT EXISTS public.workflow_worker_heartbeat_samples (
            id TEXT PRIMARY KEY,
            worker_id TEXT NOT NULL REFERENCES public.workflow_workers(id),
            tenant_id TEXT NOT NULL,
            project_id TEXT NOT NULL REFERENCES public.projects(id),
            observed_at TEXT NOT NULL,
            active_executions INTEGER NOT NULL DEFAULT 0,
            worker_status TEXT NOT NULL,
            drained BOOLEAN NOT NULL DEFAULT FALSE,
            runtime_health TEXT NOT NULL DEFAULT 'UNKNOWN'
        )
    """)
    op.execute("ALTER TABLE public.workflow_worker_heartbeat_samples OWNER TO daep_schema_owner")
    op.execute("""CREATE INDEX IF NOT EXISTS idx_workflow_worker_heartbeat_history
        ON public.workflow_worker_heartbeat_samples(tenant_id,project_id,worker_id,observed_at DESC)""")
    op.execute("ALTER TABLE public.workflow_worker_heartbeat_samples ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE public.workflow_worker_heartbeat_samples FORCE ROW LEVEL SECURITY")
    op.execute("""CREATE POLICY workflow_worker_heartbeat_samples_tenant_policy
        ON public.workflow_worker_heartbeat_samples
        USING (daep_tenant_visible(tenant_id))
        WITH CHECK (daep_tenant_visible(tenant_id))""")
    op.execute("GRANT SELECT,INSERT,DELETE ON public.workflow_worker_heartbeat_samples TO daep_runtime")
    op.execute("REVOKE daep_schema_owner FROM CURRENT_USER")


def downgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("GRANT daep_schema_owner TO CURRENT_USER")
    op.execute("DROP TABLE IF EXISTS public.workflow_worker_heartbeat_samples")
    op.execute("REVOKE daep_schema_owner FROM CURRENT_USER")
