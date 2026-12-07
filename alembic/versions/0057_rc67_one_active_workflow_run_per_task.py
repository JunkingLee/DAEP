"""RC67: enforce one active Workflow Run per task without rewriting history."""
from alembic import op

revision = "0057_rc67_one_active_workflow_run_per_task"
down_revision = "0056_rc66_workflow_run_event_sequence"
branch_labels = None
depends_on = None


def upgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("GRANT daep_schema_owner TO CURRENT_USER")
    op.execute("""DO $daep_active_run_guard$ BEGIN
        IF EXISTS (
            SELECT 1 FROM public.workflow_runs
            WHERE status='ACTIVE'
            GROUP BY tenant_id,project_id,task_id
            HAVING COUNT(*) > 1
        ) THEN
            RAISE EXCEPTION 'Multiple ACTIVE Workflow Runs exist for a task; reconcile run history before applying RC67';
        END IF;
    END $daep_active_run_guard$""")
    op.execute("""CREATE UNIQUE INDEX IF NOT EXISTS idx_workflow_runs_one_active_task
        ON public.workflow_runs(tenant_id,project_id,task_id) WHERE status='ACTIVE'""")
    op.execute("REVOKE daep_schema_owner FROM CURRENT_USER")


def downgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("GRANT daep_schema_owner TO CURRENT_USER")
    op.execute("DROP INDEX IF EXISTS public.idx_workflow_runs_one_active_task")
    op.execute("REVOKE daep_schema_owner FROM CURRENT_USER")
