"""RC91: add project-scoped GitLab integration references and immutable Artifact evidence snapshots."""
from alembic import op

revision = "0078_rc91_gitlab_engineering_evidence"
down_revision = "0077_rc90_workflow_run_restart_lineage"
branch_labels = None
depends_on = None


def upgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("GRANT daep_schema_owner TO CURRENT_USER")
    op.execute("""
        CREATE TABLE IF NOT EXISTS public.project_gitlab_integrations (
            project_id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL, base_url TEXT NOT NULL,
            gitlab_project_id TEXT NOT NULL, token_secret_ref TEXT NOT NULL,
            enabled BOOLEAN NOT NULL DEFAULT TRUE, created_by_member_id TEXT,
            updated_by_member_id TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
        )
    """)
    op.execute("""
        CREATE INDEX IF NOT EXISTS idx_project_gitlab_integrations_tenant
        ON public.project_gitlab_integrations(tenant_id,project_id)
    """)
    op.execute("""
        CREATE TABLE IF NOT EXISTS public.artifact_engineering_evidence_snapshots (
            id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL, project_id TEXT NOT NULL,
            artifact_id TEXT NOT NULL, provider TEXT NOT NULL, source_url TEXT,
            commit_sha TEXT, sync_status TEXT NOT NULL CHECK(sync_status IN ('SUCCEEDED','FAILED')),
            evidence_json TEXT NOT NULL DEFAULT '{}', error_code TEXT, fetched_at TEXT NOT NULL,
            created_by_member_id TEXT, created_at TEXT NOT NULL
        )
    """)
    op.execute("""
        CREATE INDEX IF NOT EXISTS idx_artifact_engineering_evidence_history
        ON public.artifact_engineering_evidence_snapshots(tenant_id,project_id,artifact_id,fetched_at DESC,id)
    """)
    for table in ("project_gitlab_integrations", "artifact_engineering_evidence_snapshots"):
        op.execute(f"ALTER TABLE public.{table} OWNER TO daep_schema_owner")
        op.execute(f"ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE public.{table} FORCE ROW LEVEL SECURITY")
        op.execute(f"DROP POLICY IF EXISTS daep_{table}_tenant ON public.{table}")
        op.execute(f"""
            CREATE POLICY daep_{table}_tenant ON public.{table}
            USING (public.daep_tenant_visible(tenant_id))
            WITH CHECK (public.daep_tenant_visible(tenant_id))
        """)
    op.execute("GRANT SELECT, INSERT, UPDATE ON public.project_gitlab_integrations TO daep_runtime")
    op.execute("GRANT SELECT, INSERT ON public.artifact_engineering_evidence_snapshots TO daep_runtime")
    op.execute("REVOKE daep_schema_owner FROM CURRENT_USER")


def downgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("GRANT daep_schema_owner TO CURRENT_USER")
    op.execute("DROP TABLE IF EXISTS public.artifact_engineering_evidence_snapshots")
    op.execute("DROP TABLE IF EXISTS public.project_gitlab_integrations")
    op.execute("REVOKE daep_schema_owner FROM CURRENT_USER")
