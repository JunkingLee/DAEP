"""RC70: persist lease-authorized Agent execution artifact metadata."""

from alembic import op

revision = "0060_rc70_workflow_agent_execution_artifacts"
down_revision = "0059_rc69_workflow_agent_worker_results"
branch_labels = None
depends_on = None


def upgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("GRANT daep_schema_owner TO CURRENT_USER")
    op.execute("""
        CREATE TABLE IF NOT EXISTS public.workflow_agent_execution_artifacts (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            execution_id TEXT NOT NULL REFERENCES public.workflow_agent_executions(id) ON DELETE CASCADE,
            project_id TEXT NOT NULL REFERENCES public.projects(id) ON DELETE CASCADE,
            task_id TEXT NOT NULL REFERENCES public.tasks(id) ON DELETE CASCADE,
            artifact_key TEXT NOT NULL,
            artifact_type TEXT NOT NULL,
            title TEXT NOT NULL,
            uri TEXT NOT NULL,
            commit_sha TEXT,
            metadata_json TEXT NOT NULL DEFAULT '{}',
            created_at TEXT NOT NULL,
            UNIQUE (tenant_id, execution_id, artifact_key)
        )
    """)
    op.execute("ALTER TABLE public.workflow_agent_execution_artifacts OWNER TO daep_schema_owner")
    op.execute("""
        CREATE INDEX IF NOT EXISTS idx_workflow_agent_execution_artifacts_task
        ON public.workflow_agent_execution_artifacts(tenant_id, task_id, created_at DESC)
    """)
    op.execute("ALTER TABLE public.workflow_agent_execution_artifacts ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE public.workflow_agent_execution_artifacts FORCE ROW LEVEL SECURITY")
    op.execute("""
        CREATE POLICY daep_workflow_agent_execution_artifacts_tenant
        ON public.workflow_agent_execution_artifacts
        USING (public.daep_tenant_visible(tenant_id))
        WITH CHECK (public.daep_tenant_visible(tenant_id))
    """)
    op.execute("GRANT SELECT, INSERT ON public.workflow_agent_execution_artifacts TO daep_runtime")
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON public.workflow_agent_execution_artifacts TO daep_privileged_login")
    op.execute("REVOKE daep_schema_owner FROM CURRENT_USER")


def downgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("GRANT daep_schema_owner TO CURRENT_USER")
    op.execute("DROP POLICY IF EXISTS daep_workflow_agent_execution_artifacts_tenant ON public.workflow_agent_execution_artifacts")
    op.execute("DROP TABLE IF EXISTS public.workflow_agent_execution_artifacts")
    op.execute("REVOKE daep_schema_owner FROM CURRENT_USER")
