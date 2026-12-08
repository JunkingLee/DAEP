"""RC79: add human dispatch controls to Workflow Agent executions."""
from alembic import op

revision = "0066_rc79_workflow_agent_dispatch_controls"
down_revision = "0065_rc78_workflow_agent_intervention_lifecycle"
branch_labels = None
depends_on = None


def upgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("GRANT daep_schema_owner TO CURRENT_USER")
    op.execute("""
        ALTER TABLE public.workflow_agent_executions
        ADD COLUMN IF NOT EXISTS dispatch_priority INTEGER NOT NULL DEFAULT 0
    """)
    op.execute("""
        ALTER TABLE public.workflow_agent_executions
        ADD COLUMN IF NOT EXISTS dispatch_paused_at TEXT
    """)
    op.execute("""
        ALTER TABLE public.workflow_agent_executions
        ADD COLUMN IF NOT EXISTS dispatch_paused_by TEXT
    """)
    op.execute("""
        ALTER TABLE public.workflow_agent_executions
        ADD COLUMN IF NOT EXISTS dispatch_pause_reason TEXT
    """)
    op.execute("""
        CREATE INDEX IF NOT EXISTS idx_workflow_agent_dispatch_queue
        ON public.workflow_agent_executions(status, dispatch_paused_at, dispatch_priority DESC, created_at)
    """)
    op.execute("GRANT SELECT, UPDATE ON public.workflow_agent_executions TO daep_runtime")
    op.execute("REVOKE daep_schema_owner FROM CURRENT_USER")


def downgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("GRANT daep_schema_owner TO CURRENT_USER")
    op.execute("DROP INDEX IF EXISTS public.idx_workflow_agent_dispatch_queue")
    op.execute("""
        ALTER TABLE public.workflow_agent_executions
        DROP COLUMN IF EXISTS dispatch_pause_reason,
        DROP COLUMN IF EXISTS dispatch_paused_by,
        DROP COLUMN IF EXISTS dispatch_paused_at,
        DROP COLUMN IF EXISTS dispatch_priority
    """)
    op.execute("REVOKE daep_schema_owner FROM CURRENT_USER")
