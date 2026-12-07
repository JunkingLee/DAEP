"""RC69: persist authenticated Worker execution outcomes."""

from alembic import op

revision = "0059_rc69_workflow_agent_worker_results"
down_revision = "0058_rc68_workflow_agent_worker_leases"
branch_labels = None
depends_on = None


def upgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("GRANT daep_schema_owner TO CURRENT_USER")
    op.execute("""
        ALTER TABLE public.workflow_agent_executions
        ADD COLUMN IF NOT EXISTS worker_outcome TEXT,
        ADD COLUMN IF NOT EXISTS worker_result_json TEXT NOT NULL DEFAULT '{}',
        ADD COLUMN IF NOT EXISTS worker_finished_at TEXT
    """)
    op.execute("""
        ALTER TABLE public.workflow_agent_executions
        ADD CONSTRAINT workflow_agent_executions_worker_outcome_check
        CHECK (worker_outcome IS NULL OR worker_outcome IN ('SUCCEEDED','FAILED'))
    """)
    op.execute("REVOKE daep_schema_owner FROM CURRENT_USER")


def downgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("GRANT daep_schema_owner TO CURRENT_USER")
    op.execute("""
        ALTER TABLE public.workflow_agent_executions
        DROP CONSTRAINT IF EXISTS workflow_agent_executions_worker_outcome_check,
        DROP COLUMN IF EXISTS worker_outcome,
        DROP COLUMN IF EXISTS worker_result_json,
        DROP COLUMN IF EXISTS worker_finished_at
    """)
    op.execute("REVOKE daep_schema_owner FROM CURRENT_USER")
