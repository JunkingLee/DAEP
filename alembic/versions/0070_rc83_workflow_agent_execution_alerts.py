"""RC83: record Worker attempt start times for execution alerts."""
from alembic import op

revision = "0070_rc83_workflow_agent_execution_alerts"
down_revision = "0069_rc82_workflow_agent_dispatch_controls"
branch_labels = None
depends_on = None


def upgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("GRANT daep_schema_owner TO CURRENT_USER")
    op.execute("""
        ALTER TABLE public.workflow_agent_executions
        ADD COLUMN IF NOT EXISTS worker_started_at TEXT
    """)
    op.execute("""
        CREATE INDEX IF NOT EXISTS idx_workflow_agent_execution_started
        ON public.workflow_agent_executions(tenant_id, project_id, worker_started_at)
    """)
    op.execute("GRANT SELECT, UPDATE ON public.workflow_agent_executions TO daep_runtime")
    op.execute("REVOKE daep_schema_owner FROM CURRENT_USER")


def downgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("GRANT daep_schema_owner TO CURRENT_USER")
    op.execute("DROP INDEX IF EXISTS public.idx_workflow_agent_execution_started")
    op.execute("""
        ALTER TABLE public.workflow_agent_executions
        DROP COLUMN IF EXISTS worker_started_at
    """)
    op.execute("REVOKE daep_schema_owner FROM CURRENT_USER")
