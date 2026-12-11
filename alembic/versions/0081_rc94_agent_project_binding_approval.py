"""RC94: add two-party Agent project binding requests and approval audit."""

from alembic import op

revision = "0081_rc94_agent_project_binding_approval"
down_revision = "0080_rc93_workflow_retry_policy_bounds"
branch_labels = None
depends_on = None


def upgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("GRANT daep_schema_owner TO CURRENT_USER")
    op.execute("""
        CREATE TABLE IF NOT EXISTS public.agent_project_binding_requests (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            project_id TEXT NOT NULL REFERENCES public.projects(id),
            agent_id TEXT NOT NULL REFERENCES public.agents(id),
            owner_member_id TEXT NOT NULL REFERENCES public.members(id),
            requested_by_member_id TEXT NOT NULL REFERENCES public.members(id),
            role TEXT NOT NULL DEFAULT 'member' CHECK (role='member'),
            work_function TEXT NOT NULL DEFAULT 'other'
                CHECK (work_function IN ('developer','tester','product','architect','other')),
            status TEXT NOT NULL DEFAULT 'PENDING'
                CHECK (status IN ('PENDING','APPROVED','REJECTED')),
            reviewed_by_member_id TEXT REFERENCES public.members(id),
            reviewed_at TEXT,
            review_note TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
    """)
    op.execute("""
        CREATE UNIQUE INDEX IF NOT EXISTS uq_agent_project_binding_requests_pending
        ON public.agent_project_binding_requests(project_id,agent_id)
        WHERE status='PENDING'
    """)
    op.execute("""
        CREATE INDEX IF NOT EXISTS idx_agent_project_binding_requests_owner
        ON public.agent_project_binding_requests(tenant_id,owner_member_id,created_at DESC)
    """)
    op.execute("""
        CREATE INDEX IF NOT EXISTS idx_agent_project_binding_requests_project
        ON public.agent_project_binding_requests(tenant_id,project_id,status,created_at DESC)
    """)
    table = "agent_project_binding_requests"
    op.execute(f"ALTER TABLE public.{table} OWNER TO daep_schema_owner")
    op.execute(f"ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE public.{table} FORCE ROW LEVEL SECURITY")
    op.execute(f"DROP POLICY IF EXISTS daep_{table}_tenant ON public.{table}")
    op.execute(f"""
        CREATE POLICY daep_{table}_tenant ON public.{table}
        USING (public.daep_tenant_visible(tenant_id))
        WITH CHECK (public.daep_tenant_visible(tenant_id))
    """)
    op.execute(f"GRANT SELECT, INSERT, UPDATE ON public.{table} TO daep_runtime")
    op.execute("REVOKE daep_schema_owner FROM CURRENT_USER")


def downgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("GRANT daep_schema_owner TO CURRENT_USER")
    op.execute("DROP TABLE IF EXISTS public.agent_project_binding_requests")
    op.execute("REVOKE daep_schema_owner FROM CURRENT_USER")
