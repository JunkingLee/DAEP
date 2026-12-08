"""RC76: schedule bounded automatic retries after Worker-reported failures."""

from alembic import op

revision = "0063_rc76_workflow_agent_failure_retry_schedule"
down_revision = "0062_rc72_workflow_agent_execution_retries"
branch_labels = None
depends_on = None


def upgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("GRANT daep_schema_owner TO CURRENT_USER")
    op.execute("""
        ALTER TABLE public.workflow_agent_executions
        ADD COLUMN IF NOT EXISTS available_at TEXT
    """)
    op.execute("""
        CREATE INDEX IF NOT EXISTS idx_workflow_agent_executions_available
        ON public.workflow_agent_executions(status, available_at, created_at)
    """)
    op.execute("GRANT SELECT, INSERT, UPDATE ON public.workflow_agent_executions TO daep_runtime")
    op.execute("REVOKE daep_schema_owner FROM CURRENT_USER")


def downgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("GRANT daep_schema_owner TO CURRENT_USER")
    op.execute("DROP INDEX IF EXISTS public.idx_workflow_agent_executions_available")
    op.execute("""
        ALTER TABLE public.workflow_agent_executions
        DROP COLUMN IF EXISTS available_at
    """)
    op.execute("REVOKE daep_schema_owner FROM CURRENT_USER")
