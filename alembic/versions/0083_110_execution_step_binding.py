"""1.1.0 Phase 2: bind Agent Execution to Workflow Step Instance."""

from alembic import op

revision = "0083_110_execution_step_binding"
down_revision = "0082_110_runtime_domain_instances"
branch_labels = None
depends_on = None


def upgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("GRANT daep_schema_owner TO CURRENT_USER")
    op.execute("""
        ALTER TABLE public.workflow_agent_executions
        ADD COLUMN IF NOT EXISTS step_instance_id TEXT
        REFERENCES public.workflow_step_instances(id) ON DELETE SET NULL
    """)
    op.execute("""
        CREATE INDEX IF NOT EXISTS idx_workflow_agent_executions_step_instance
        ON public.workflow_agent_executions(tenant_id, step_instance_id, created_at, id)
    """)
    op.execute("REVOKE daep_schema_owner FROM CURRENT_USER")


def downgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("GRANT daep_schema_owner TO CURRENT_USER")
    op.execute("DROP INDEX IF EXISTS public.idx_workflow_agent_executions_step_instance")
    op.execute("""
        ALTER TABLE public.workflow_agent_executions
        DROP COLUMN IF EXISTS step_instance_id
    """)
    op.execute("REVOKE daep_schema_owner FROM CURRENT_USER")
