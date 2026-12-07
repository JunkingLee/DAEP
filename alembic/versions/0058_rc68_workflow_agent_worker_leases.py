"""RC68: add Worker lease and heartbeat metadata to Agent executions."""

from alembic import op

revision = "0058_rc68_workflow_agent_worker_leases"
down_revision = "0057_rc67_one_active_workflow_run_per_task"
branch_labels = None
depends_on = None


def upgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("GRANT daep_schema_owner TO CURRENT_USER")
    op.execute("""
        ALTER TABLE public.workflow_agent_executions
        ADD COLUMN IF NOT EXISTS worker_id TEXT,
        ADD COLUMN IF NOT EXISTS lease_token TEXT,
        ADD COLUMN IF NOT EXISTS lease_expires_at TEXT,
        ADD COLUMN IF NOT EXISTS heartbeat_at TEXT,
        ADD COLUMN IF NOT EXISTS attempt_count INTEGER NOT NULL DEFAULT 0
    """)
    op.execute("""
        CREATE INDEX IF NOT EXISTS idx_workflow_agent_executions_worker_lease
        ON public.workflow_agent_executions(status, lease_expires_at, created_at)
    """)
    op.execute("""
        CREATE TABLE IF NOT EXISTS public.workflow_agent_execution_worker_events (
            id TEXT PRIMARY KEY,
            execution_id TEXT NOT NULL REFERENCES public.workflow_agent_executions(id),
            tenant_id TEXT NOT NULL,
            worker_id TEXT NOT NULL,
            event_type TEXT NOT NULL,
            payload_json TEXT NOT NULL,
            created_at TEXT NOT NULL
        )
    """)
    op.execute("""
        CREATE INDEX IF NOT EXISTS idx_workflow_agent_worker_events_execution
        ON public.workflow_agent_execution_worker_events(tenant_id, execution_id, created_at)
    """)
    op.execute("ALTER TABLE public.workflow_agent_execution_worker_events OWNER TO daep_schema_owner")
    op.execute("ALTER TABLE public.workflow_agent_execution_worker_events ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE public.workflow_agent_execution_worker_events FORCE ROW LEVEL SECURITY")
    op.execute("DROP POLICY IF EXISTS daep_workflow_agent_worker_events_tenant ON public.workflow_agent_execution_worker_events")
    op.execute("""
        CREATE POLICY daep_workflow_agent_worker_events_tenant
        ON public.workflow_agent_execution_worker_events
        USING (public.daep_tenant_visible(tenant_id))
        WITH CHECK (public.daep_tenant_visible(tenant_id))
    """)
    op.execute("GRANT SELECT, INSERT ON public.workflow_agent_execution_worker_events TO daep_runtime")
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON public.workflow_agent_execution_worker_events TO daep_privileged_login")
    op.execute("REVOKE daep_schema_owner FROM CURRENT_USER")


def downgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("GRANT daep_schema_owner TO CURRENT_USER")
    op.execute("DROP TABLE IF EXISTS public.workflow_agent_execution_worker_events")
    op.execute("DROP INDEX IF EXISTS public.idx_workflow_agent_executions_worker_lease")
    op.execute("""
        ALTER TABLE public.workflow_agent_executions
        DROP COLUMN IF EXISTS worker_id,
        DROP COLUMN IF EXISTS lease_token,
        DROP COLUMN IF EXISTS lease_expires_at,
        DROP COLUMN IF EXISTS heartbeat_at,
        DROP COLUMN IF EXISTS attempt_count
    """)
    op.execute("REVOKE daep_schema_owner FROM CURRENT_USER")
