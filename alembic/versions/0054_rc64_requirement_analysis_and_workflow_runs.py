"""RC64: requirement analysis approvals and Workflow Run execution history."""
from alembic import op

revision = "0054_rc64_requirement_analysis_and_workflow_runs"
down_revision = "0053_rc63_workflow_agent_executions"
branch_labels = None
depends_on = None


def upgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("""CREATE TABLE IF NOT EXISTS public.workflow_runs (
        id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL, project_id TEXT NOT NULL REFERENCES public.projects(id),
        task_id TEXT NOT NULL REFERENCES public.tasks(id),
        status TEXT NOT NULL CHECK(status IN ('ACTIVE','COMPLETED','CANCELLED')),
        current_stage_key TEXT NOT NULL, workflow_snapshot_json TEXT NOT NULL,
        started_at TEXT NOT NULL, updated_at TEXT NOT NULL, completed_at TEXT,
        UNIQUE(tenant_id,id))""")
    op.execute("""CREATE INDEX IF NOT EXISTS idx_workflow_runs_project_stage
        ON public.workflow_runs(tenant_id,project_id,status,current_stage_key,updated_at DESC)""")
    op.execute("""CREATE TABLE IF NOT EXISTS public.workflow_run_events (
        id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL, workflow_run_id TEXT NOT NULL,
        project_id TEXT NOT NULL REFERENCES public.projects(id), task_id TEXT NOT NULL REFERENCES public.tasks(id),
        event_type TEXT NOT NULL, from_stage_key TEXT, to_stage_key TEXT NOT NULL,
        actor_member_id TEXT, actor_type TEXT NOT NULL DEFAULT 'MEMBER', comment TEXT NOT NULL DEFAULT '',
        stage_snapshot_json TEXT NOT NULL, created_at TEXT NOT NULL)""")
    op.execute("""CREATE INDEX IF NOT EXISTS idx_workflow_run_events_run
        ON public.workflow_run_events(tenant_id,workflow_run_id,created_at,id)""")
    op.execute("""CREATE TABLE IF NOT EXISTS public.requirement_analyses (
        id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL, project_id TEXT NOT NULL REFERENCES public.projects(id),
        title TEXT NOT NULL, description TEXT NOT NULL, acceptance_criteria_json TEXT NOT NULL,
        business_context TEXT NOT NULL, scenarios_json TEXT NOT NULL, scope_json TEXT NOT NULL,
        risks_json TEXT NOT NULL, source_reference TEXT NOT NULL, author_type TEXT NOT NULL,
        author_member_id TEXT, author_agent_id TEXT,
        status TEXT NOT NULL CHECK(status IN ('SUBMITTED','APPROVED','REJECTED','CHANGES_REQUESTED','CONVERTED')),
        version INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
        UNIQUE(tenant_id,id))""")
    op.execute("""CREATE INDEX IF NOT EXISTS idx_requirement_analyses_project
        ON public.requirement_analyses(tenant_id,project_id,status,created_at DESC)""")
    op.execute("""CREATE TABLE IF NOT EXISTS public.requirement_analysis_reviews (
        id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL, project_id TEXT NOT NULL REFERENCES public.projects(id),
        analysis_id TEXT NOT NULL, analysis_version INTEGER NOT NULL,
        reviewer_member_id TEXT NOT NULL REFERENCES public.members(id), decision TEXT NOT NULL,
        comment TEXT NOT NULL DEFAULT '', requirement_id TEXT REFERENCES public.requirements(id),
        created_at TEXT NOT NULL)""")
    op.execute("""CREATE INDEX IF NOT EXISTS idx_requirement_analysis_reviews
        ON public.requirement_analysis_reviews(tenant_id,analysis_id,created_at)""")
    op.execute("""CREATE TABLE IF NOT EXISTS public.requirement_analysis_links (
        analysis_id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL, project_id TEXT NOT NULL REFERENCES public.projects(id),
        requirement_id TEXT NOT NULL UNIQUE REFERENCES public.requirements(id),
        analysis_version INTEGER NOT NULL, review_id TEXT NOT NULL, created_at TEXT NOT NULL)""")
    tables = (
        ("workflow_runs","daep_workflow_runs_tenant"),
        ("workflow_run_events","daep_workflow_run_events_tenant"),
        ("requirement_analyses","daep_requirement_analyses_tenant"),
        ("requirement_analysis_reviews","daep_requirement_analysis_reviews_tenant"),
        ("requirement_analysis_links","daep_requirement_analysis_links_tenant"),
    )
    for table, policy in tables:
        op.execute(f"ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE public.{table} FORCE ROW LEVEL SECURITY")
        op.execute(f"DROP POLICY IF EXISTS {policy} ON public.{table}")
        op.execute(f"""CREATE POLICY {policy} ON public.{table}
            USING (public.daep_tenant_visible(tenant_id))
            WITH CHECK (public.daep_tenant_visible(tenant_id))""")
        op.execute(f"GRANT SELECT, INSERT, UPDATE ON public.{table} TO daep_runtime")
        op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON public.{table} TO daep_privileged_login")
    op.execute("GRANT daep_schema_owner TO CURRENT_USER")
    op.execute("""DO $daep_owner_transfer$ DECLARE item record; BEGIN
        FOR item IN SELECT tablename FROM pg_tables WHERE schemaname='public'
        LOOP EXECUTE format('ALTER TABLE public.%I OWNER TO daep_schema_owner',item.tablename); END LOOP;
        FOR item IN SELECT sequencename FROM pg_sequences WHERE schemaname='public'
        LOOP EXECUTE format('ALTER SEQUENCE public.%I OWNER TO daep_schema_owner',item.sequencename); END LOOP;
        END $daep_owner_transfer$""")
    op.execute("REVOKE daep_schema_owner FROM CURRENT_USER")


def downgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    for table, policy in (
        ("requirement_analysis_links","daep_requirement_analysis_links_tenant"),
        ("requirement_analysis_reviews","daep_requirement_analysis_reviews_tenant"),
        ("requirement_analyses","daep_requirement_analyses_tenant"),
        ("workflow_run_events","daep_workflow_run_events_tenant"),
        ("workflow_runs","daep_workflow_runs_tenant"),
    ):
        op.execute(f"DROP POLICY IF EXISTS {policy} ON public.{table}")
        op.execute(f"ALTER TABLE public.{table} NO FORCE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE public.{table} DISABLE ROW LEVEL SECURITY")
        op.execute(f"DROP TABLE IF EXISTS public.{table}")
