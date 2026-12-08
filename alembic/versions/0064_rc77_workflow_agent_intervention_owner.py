"""RC77: persist human ownership of Workflow Agent interventions."""

from alembic import op

revision = "0064_rc77_workflow_agent_intervention_owner"
down_revision = "0063_rc76_workflow_agent_failure_retry_schedule"
branch_labels = None
depends_on = None


def upgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("GRANT daep_schema_owner TO CURRENT_USER")
    op.execute("""
        ALTER TABLE public.workflow_agent_executions
        ADD COLUMN IF NOT EXISTS assigned_to_member_id TEXT
    """)
    op.execute("""
        ALTER TABLE public.workflow_agent_executions
        ADD COLUMN IF NOT EXISTS assigned_by_member_id TEXT
    """)
    op.execute("""
        ALTER TABLE public.workflow_agent_executions
        ADD COLUMN IF NOT EXISTS assigned_at TEXT
    """)
    op.execute("""
        CREATE INDEX IF NOT EXISTS idx_workflow_agent_intervention_assignee
        ON public.workflow_agent_executions(tenant_id, project_id, assigned_to_member_id)
    """)
    op.execute("GRANT SELECT, UPDATE ON public.workflow_agent_executions TO daep_runtime")
    op.execute("REVOKE daep_schema_owner FROM CURRENT_USER")


def downgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("GRANT daep_schema_owner TO CURRENT_USER")
    op.execute("DROP INDEX IF EXISTS public.idx_workflow_agent_intervention_assignee")
    op.execute("""
        ALTER TABLE public.workflow_agent_executions
        DROP COLUMN IF EXISTS assigned_at,
        DROP COLUMN IF EXISTS assigned_by_member_id,
        DROP COLUMN IF EXISTS assigned_to_member_id
    """)
    op.execute("REVOKE daep_schema_owner FROM CURRENT_USER")
