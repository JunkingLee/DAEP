"""RC84: register Worker instances with per-instance credentials and lifecycle state."""
from alembic import op

revision = "0071_rc84_workflow_worker_registry"
down_revision = "0070_rc83_workflow_agent_execution_alerts"
branch_labels = None
depends_on = None


def upgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("GRANT daep_schema_owner TO CURRENT_USER")
    op.execute("""
        CREATE TABLE IF NOT EXISTS public.workflow_workers (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            project_id TEXT NOT NULL REFERENCES public.projects(id),
            name TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'ACTIVE' CHECK(status IN ('ACTIVE','DRAINING','OFFLINE','MAINTENANCE','REVOKED')),
            token_hash TEXT UNIQUE NOT NULL,
            capabilities_json TEXT NOT NULL DEFAULT '[]',
            max_concurrency INTEGER NOT NULL DEFAULT 5 CHECK(max_concurrency BETWEEN 1 AND 100),
            created_by_member_id TEXT NOT NULL REFERENCES public.members(id),
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            last_seen_at TEXT
        )
    """)
    op.execute("ALTER TABLE public.workflow_workers OWNER TO daep_schema_owner")
    op.execute("CREATE INDEX IF NOT EXISTS idx_workflow_workers_scope_status ON public.workflow_workers(tenant_id,project_id,status,created_at DESC)")
    op.execute("ALTER TABLE public.workflow_workers ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE public.workflow_workers FORCE ROW LEVEL SECURITY")
    op.execute("""CREATE POLICY workflow_workers_tenant_policy ON public.workflow_workers
        USING (daep_tenant_visible(tenant_id)) WITH CHECK (daep_tenant_visible(tenant_id))""")
    op.execute("GRANT SELECT,INSERT,UPDATE,DELETE ON public.workflow_workers TO daep_runtime")
    op.execute("REVOKE daep_schema_owner FROM CURRENT_USER")


def downgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("GRANT daep_schema_owner TO CURRENT_USER")
    op.execute("DROP TABLE IF EXISTS public.workflow_workers")
    op.execute("REVOKE daep_schema_owner FROM CURRENT_USER")
