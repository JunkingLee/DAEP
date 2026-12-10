"""RC93: align Workflow Agent retry policy constraints with runtime bounds."""

from alembic import op

revision = "0080_rc93_workflow_retry_policy_bounds"
down_revision = "0079_rc92_workflow_worker_schema_owner"
branch_labels = None
depends_on = None


def upgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("GRANT daep_schema_owner TO CURRENT_USER")
    # Runtime policy permits 0..10 retries and a zero-second retry delay.
    # RC63's original CHECK constraints were narrower and could reject valid
    # orchestrator plans after the policy bounds were expanded.
    op.execute("""
        ALTER TABLE public.workflow_agent_executions
        DROP CONSTRAINT IF EXISTS workflow_agent_executions_max_retries_check
    """)
    op.execute("""
        ALTER TABLE public.workflow_agent_executions
        ADD CONSTRAINT workflow_agent_executions_max_retries_check
        CHECK (max_retries BETWEEN 0 AND 10)
    """)
    op.execute("""
        ALTER TABLE public.workflow_agent_executions
        DROP CONSTRAINT IF EXISTS workflow_agent_executions_retry_delay_seconds_check
    """)
    op.execute("""
        ALTER TABLE public.workflow_agent_executions
        ADD CONSTRAINT workflow_agent_executions_retry_delay_seconds_check
        CHECK (retry_delay_seconds BETWEEN 0 AND 3600)
    """)
    op.execute("REVOKE daep_schema_owner FROM CURRENT_USER")


def downgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("GRANT daep_schema_owner TO CURRENT_USER")
    op.execute("""
        ALTER TABLE public.workflow_agent_executions
        DROP CONSTRAINT IF EXISTS workflow_agent_executions_max_retries_check
    """)
    op.execute("""
        ALTER TABLE public.workflow_agent_executions
        ADD CONSTRAINT workflow_agent_executions_max_retries_check
        CHECK (max_retries BETWEEN 0 AND 5)
    """)
    op.execute("""
        ALTER TABLE public.workflow_agent_executions
        DROP CONSTRAINT IF EXISTS workflow_agent_executions_retry_delay_seconds_check
    """)
    op.execute("""
        ALTER TABLE public.workflow_agent_executions
        ADD CONSTRAINT workflow_agent_executions_retry_delay_seconds_check
        CHECK (retry_delay_seconds BETWEEN 1 AND 3600)
    """)
    op.execute("REVOKE daep_schema_owner FROM CURRENT_USER")
