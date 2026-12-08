"""RC78: persist Workflow Agent intervention lifecycle."""

from alembic import op

revision = "0065_rc78_workflow_agent_intervention_lifecycle"
down_revision = "0064_rc77_workflow_agent_intervention_owner"
branch_labels = None
depends_on = None


def upgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("GRANT daep_schema_owner TO CURRENT_USER")
    op.execute("""
        ALTER TABLE public.workflow_agent_executions
        ADD COLUMN IF NOT EXISTS intervention_status TEXT NOT NULL DEFAULT 'OPEN'
    """)
    op.execute("""
        ALTER TABLE public.workflow_agent_executions
        ADD COLUMN IF NOT EXISTS intervention_acknowledged_at TEXT
    """)
    op.execute("""
        ALTER TABLE public.workflow_agent_executions
        ADD COLUMN IF NOT EXISTS intervention_resolved_at TEXT
    """)
    op.execute("""
        ALTER TABLE public.workflow_agent_executions
        ADD COLUMN IF NOT EXISTS intervention_resolution_note TEXT
    """)
    op.execute("""
        CREATE INDEX IF NOT EXISTS idx_workflow_agent_intervention_status
        ON public.workflow_agent_executions(tenant_id, project_id, intervention_status)
    """)
    op.execute("GRANT SELECT, UPDATE ON public.workflow_agent_executions TO daep_runtime")
    op.execute("REVOKE daep_schema_owner FROM CURRENT_USER")


def downgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("GRANT daep_schema_owner TO CURRENT_USER")
    op.execute("DROP INDEX IF EXISTS public.idx_workflow_agent_intervention_status")
    op.execute("""
        ALTER TABLE public.workflow_agent_executions
        DROP COLUMN IF EXISTS intervention_resolution_note,
        DROP COLUMN IF EXISTS intervention_resolved_at,
        DROP COLUMN IF EXISTS intervention_acknowledged_at,
        DROP COLUMN IF EXISTS intervention_status
    """)
    op.execute("REVOKE daep_schema_owner FROM CURRENT_USER")
