"""RC80: persist human-managed SDLC feedback work items."""

from alembic import op

revision = "0067_rc80_sdlc_feedback_items"
down_revision = "0066_rc79_workflow_intervention_root_cause"
branch_labels = None
depends_on = None


def upgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("GRANT daep_schema_owner TO CURRENT_USER")
    op.execute("""
        CREATE TABLE IF NOT EXISTS public.workflow_sdlc_feedback_items (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            project_id TEXT NOT NULL,
            requirement_id TEXT NOT NULL,
            task_id TEXT NOT NULL,
            workflow_run_id TEXT NOT NULL,
            execution_id TEXT NOT NULL UNIQUE,
            feedback_stage_key TEXT NOT NULL,
            root_cause_category TEXT NOT NULL,
            root_cause_note TEXT NOT NULL,
            corrective_action TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'OPEN'
                CHECK(status IN ('OPEN','IN_PROGRESS','DONE')),
            assigned_to_member_id TEXT,
            created_by_member_id TEXT NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            completed_at TEXT
        )
    """)
    op.execute("""
        CREATE INDEX IF NOT EXISTS idx_workflow_sdlc_feedback_project
        ON public.workflow_sdlc_feedback_items(tenant_id, project_id, status, created_at DESC)
    """)
    op.execute("GRANT SELECT, INSERT, UPDATE ON public.workflow_sdlc_feedback_items TO daep_runtime")
    op.execute("ALTER TABLE public.workflow_sdlc_feedback_items ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE public.workflow_sdlc_feedback_items FORCE ROW LEVEL SECURITY")
    op.execute("""
        CREATE POLICY workflow_sdlc_feedback_tenant_policy
        ON public.workflow_sdlc_feedback_items
        USING (tenant_id = current_setting('app.tenant_id', true)
               OR current_setting('app.platform_admin', true) = 'true')
        WITH CHECK (tenant_id = current_setting('app.tenant_id', true)
                    OR current_setting('app.platform_admin', true) = 'true')
    """)
    op.execute("REVOKE daep_schema_owner FROM CURRENT_USER")


def downgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("GRANT daep_schema_owner TO CURRENT_USER")
    op.execute("DROP TABLE IF EXISTS public.workflow_sdlc_feedback_items")
    op.execute("REVOKE daep_schema_owner FROM CURRENT_USER")
