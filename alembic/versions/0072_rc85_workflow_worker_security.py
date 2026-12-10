"""RC85: audit Worker credential and maintenance lifecycle operations."""
from alembic import op

revision = "0072_rc85_workflow_worker_security"
down_revision = "0071_rc84_workflow_worker_registry"
branch_labels = None
depends_on = None


def upgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("GRANT daep_schema_owner TO CURRENT_USER")
    op.execute("""
        CREATE TABLE IF NOT EXISTS public.workflow_worker_events (
            id TEXT PRIMARY KEY,
            worker_id TEXT NOT NULL REFERENCES public.workflow_workers(id),
            tenant_id TEXT NOT NULL,
            project_id TEXT NOT NULL REFERENCES public.projects(id),
            actor_member_id TEXT NOT NULL REFERENCES public.members(id),
            event_type TEXT NOT NULL,
            details_json TEXT NOT NULL DEFAULT '{}',
            created_at TEXT NOT NULL
        )
    """)
    op.execute("ALTER TABLE public.workflow_worker_events OWNER TO daep_schema_owner")
    op.execute("CREATE INDEX IF NOT EXISTS idx_workflow_worker_events_scope ON public.workflow_worker_events(tenant_id,project_id,worker_id,created_at DESC)")
    op.execute("ALTER TABLE public.workflow_worker_events ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE public.workflow_worker_events FORCE ROW LEVEL SECURITY")
    op.execute("""CREATE POLICY workflow_worker_events_tenant_policy ON public.workflow_worker_events
        USING (daep_tenant_visible(tenant_id)) WITH CHECK (daep_tenant_visible(tenant_id))""")
    op.execute("GRANT SELECT,INSERT ON public.workflow_worker_events TO daep_runtime")
    op.execute("REVOKE daep_schema_owner FROM CURRENT_USER")


def downgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("GRANT daep_schema_owner TO CURRENT_USER")
    op.execute("DROP TABLE IF EXISTS public.workflow_worker_events")
    op.execute("REVOKE daep_schema_owner FROM CURRENT_USER")
