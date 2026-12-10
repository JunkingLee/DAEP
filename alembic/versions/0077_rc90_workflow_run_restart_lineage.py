"""RC90: preserve Workflow Run restart lineage and idempotency."""
from alembic import op

revision = "0077_rc90_workflow_run_restart_lineage"
down_revision = "0076_rc89_workflow_run_snapshot_integrity"
branch_labels = None
depends_on = None


def upgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("GRANT daep_schema_owner TO CURRENT_USER")
    op.execute("ALTER TABLE public.workflow_runs ADD COLUMN IF NOT EXISTS parent_run_id TEXT")
    op.execute("ALTER TABLE public.workflow_runs ADD COLUMN IF NOT EXISTS restart_idempotency_key TEXT")
    op.execute("ALTER TABLE public.workflow_runs ADD COLUMN IF NOT EXISTS restart_reason TEXT")
    op.execute("""CREATE UNIQUE INDEX IF NOT EXISTS idx_workflow_runs_restart_idempotency
        ON public.workflow_runs(tenant_id,project_id,task_id,restart_idempotency_key)
        WHERE restart_idempotency_key IS NOT NULL""")
    op.execute("REVOKE daep_schema_owner FROM CURRENT_USER")


def downgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("GRANT daep_schema_owner TO CURRENT_USER")
    op.execute("DROP INDEX IF EXISTS public.idx_workflow_runs_restart_idempotency")
    op.execute("ALTER TABLE public.workflow_runs DROP COLUMN IF EXISTS restart_reason")
    op.execute("ALTER TABLE public.workflow_runs DROP COLUMN IF EXISTS restart_idempotency_key")
    op.execute("ALTER TABLE public.workflow_runs DROP COLUMN IF EXISTS parent_run_id")
    op.execute("REVOKE daep_schema_owner FROM CURRENT_USER")
