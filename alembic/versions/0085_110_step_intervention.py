"""1.1.0 Phase 6: explicit Workflow Step intervention and pause/resume facts."""
from alembic import op

revision = "0085_110_step_intervention"
down_revision = "0084_110_human_step_execution"
branch_labels = None
depends_on = None

def upgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("GRANT daep_schema_owner TO CURRENT_USER")
    op.execute("""ALTER TABLE public.workflow_step_instances DROP CONSTRAINT IF EXISTS workflow_step_instances_status_check""")
    op.execute("""ALTER TABLE public.workflow_step_instances ADD CONSTRAINT workflow_step_instances_status_check CHECK (status IN ('PENDING','READY','RUNNING','PAUSED','COMPLETED','REJECTED','FAILED','CANCELLED'))""")
    op.execute("""CREATE TABLE IF NOT EXISTS public.workflow_step_interventions (
        id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL,
        workflow_run_id TEXT NOT NULL REFERENCES public.workflow_runs(id) ON DELETE CASCADE,
        step_instance_id TEXT NOT NULL REFERENCES public.workflow_step_instances(id) ON DELETE CASCADE,
        status TEXT NOT NULL DEFAULT 'OPEN' CHECK (status IN ('OPEN','RESOLVED','CANCELLED')),
        reason TEXT NOT NULL, created_by_member_id TEXT NOT NULL REFERENCES public.members(id),
        resolution_note TEXT NOT NULL DEFAULT '', resolved_by_member_id TEXT REFERENCES public.members(id),
        created_at TEXT NOT NULL, resolved_at TEXT, idempotency_key TEXT NOT NULL,
        UNIQUE (tenant_id,id), UNIQUE (tenant_id,idempotency_key))""")
    op.execute("""CREATE INDEX IF NOT EXISTS idx_workflow_step_interventions_step
        ON public.workflow_step_interventions(tenant_id,step_instance_id,status,created_at DESC)""")
    op.execute("""ALTER TABLE public.workflow_step_interventions ENABLE ROW LEVEL SECURITY""")
    op.execute("""ALTER TABLE public.workflow_step_interventions FORCE ROW LEVEL SECURITY""")
    op.execute("""CREATE POLICY daep_workflow_step_interventions_tenant ON public.workflow_step_interventions
        USING (public.daep_tenant_visible(tenant_id)) WITH CHECK (public.daep_tenant_visible(tenant_id))""")
    op.execute("GRANT SELECT,INSERT,UPDATE ON public.workflow_step_interventions TO daep_runtime")
    op.execute("GRANT SELECT,INSERT,UPDATE,DELETE ON public.workflow_step_interventions TO daep_privileged_login")
    op.execute("ALTER TABLE public.workflow_step_interventions OWNER TO daep_schema_owner")
    op.execute("REVOKE daep_schema_owner FROM CURRENT_USER")

def downgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("GRANT daep_schema_owner TO CURRENT_USER")
    op.execute("DROP POLICY IF EXISTS daep_workflow_step_interventions_tenant ON public.workflow_step_interventions")
    op.execute("DROP TABLE IF EXISTS public.workflow_step_interventions")
    op.execute("ALTER TABLE public.workflow_step_instances DROP CONSTRAINT IF EXISTS workflow_step_instances_status_check")
    op.execute("""ALTER TABLE public.workflow_step_instances ADD CONSTRAINT workflow_step_instances_status_check CHECK (status IN ('PENDING','READY','RUNNING','COMPLETED','REJECTED','FAILED','CANCELLED'))""")
    op.execute("REVOKE daep_schema_owner FROM CURRENT_USER")
