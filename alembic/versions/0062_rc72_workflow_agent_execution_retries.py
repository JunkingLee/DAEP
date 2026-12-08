"""RC72: link Agent execution retry lineage and superseded attempts."""

from alembic import op

revision = "0062_rc72_workflow_agent_execution_retries"
down_revision = "0061_rc71_workflow_agent_artifact_review"
branch_labels = None
depends_on = None


def upgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("GRANT daep_schema_owner TO CURRENT_USER")
    op.execute("""
        ALTER TABLE public.workflow_agent_executions
        ADD COLUMN IF NOT EXISTS retry_of_execution_id TEXT
            REFERENCES public.workflow_agent_executions(id),
        ADD COLUMN IF NOT EXISTS superseded_by_execution_id TEXT
            REFERENCES public.workflow_agent_executions(id)
    """)
    op.execute("""
        CREATE INDEX IF NOT EXISTS idx_workflow_agent_execution_retry_parent
        ON public.workflow_agent_executions(tenant_id, retry_of_execution_id)
    """)
    op.execute("""
        CREATE INDEX IF NOT EXISTS idx_workflow_agent_execution_active_lineage
        ON public.workflow_agent_executions(tenant_id, workflow_run_id, task_id, stage_key)
        WHERE superseded_by_execution_id IS NULL
    """)
    op.execute("GRANT SELECT, INSERT, UPDATE ON public.workflow_agent_executions TO daep_runtime")
    op.execute("REVOKE daep_schema_owner FROM CURRENT_USER")


def downgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("GRANT daep_schema_owner TO CURRENT_USER")
    op.execute("DROP INDEX IF EXISTS public.idx_workflow_agent_execution_active_lineage")
    op.execute("DROP INDEX IF EXISTS public.idx_workflow_agent_execution_retry_parent")
    op.execute("""
        ALTER TABLE public.workflow_agent_executions
        DROP COLUMN IF EXISTS superseded_by_execution_id,
        DROP COLUMN IF EXISTS retry_of_execution_id
    """)
    op.execute("REVOKE daep_schema_owner FROM CURRENT_USER")
