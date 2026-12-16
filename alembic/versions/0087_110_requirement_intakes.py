"""Queue human requirement intakes for explicitly assigned project Agents."""
from alembic import op

revision = "0087_110_requirement_intakes"
down_revision = "0086_110_workflow_versions"
branch_labels = depends_on = None


def upgrade():
    op.execute("GRANT daep_schema_owner TO CURRENT_USER")
    op.execute("""CREATE TABLE public.requirement_intakes (
        id TEXT PRIMARY KEY,
        tenant_id TEXT NOT NULL REFERENCES public.tenants(id),
        project_id TEXT NOT NULL REFERENCES public.projects(id) ON DELETE CASCADE,
        title TEXT NOT NULL, description TEXT NOT NULL, source_reference TEXT NOT NULL DEFAULT '',
        created_by TEXT NOT NULL REFERENCES public.members(id), created_at TEXT NOT NULL,
        request_key TEXT,
        status TEXT NOT NULL DEFAULT 'WAITING'
            CHECK (status IN ('WAITING','ASSIGNED','IN_ANALYSIS','ANALYZED')),
        assigned_agent_id TEXT REFERENCES public.agents(id),
        claim_token TEXT, claim_expires_at TEXT, last_error TEXT,
        analysis_id TEXT UNIQUE REFERENCES public.requirement_analyses(id), submission_digest TEXT,
        UNIQUE (tenant_id,project_id,created_by,request_key),
        CHECK ((status='WAITING' AND assigned_agent_id IS NULL)
            OR (status<>'WAITING' AND assigned_agent_id IS NOT NULL)),
        CHECK ((status IN ('IN_ANALYSIS','ANALYZED') AND claim_token IS NOT NULL AND claim_expires_at IS NOT NULL)
            OR (status IN ('WAITING','ASSIGNED') AND claim_token IS NULL AND claim_expires_at IS NULL)),
        CHECK ((status='ANALYZED' AND analysis_id IS NOT NULL AND submission_digest IS NOT NULL)
            OR (status<>'ANALYZED' AND analysis_id IS NULL AND submission_digest IS NULL))
    )""")
    op.execute("""CREATE INDEX idx_requirement_intakes_project
        ON public.requirement_intakes(tenant_id,project_id,created_at DESC)""")
    op.execute("""CREATE INDEX idx_requirement_intakes_agent
        ON public.requirement_intakes(tenant_id,project_id,assigned_agent_id,status)""")
    op.execute("ALTER TABLE public.requirement_intakes ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE public.requirement_intakes FORCE ROW LEVEL SECURITY")
    op.execute("""CREATE POLICY daep_requirement_intakes_tenant ON public.requirement_intakes
        USING (public.daep_tenant_visible(tenant_id))
        WITH CHECK (public.daep_tenant_visible(tenant_id) AND EXISTS (
            SELECT 1 FROM public.projects p WHERE p.id=requirement_intakes.project_id
                AND p.tenant_id=requirement_intakes.tenant_id))""")
    op.execute("ALTER TABLE public.requirement_intakes OWNER TO daep_schema_owner")
    op.execute("GRANT SELECT,INSERT,UPDATE ON public.requirement_intakes TO daep_runtime,daep_privileged_login")
    op.execute("REVOKE daep_schema_owner FROM CURRENT_USER")


def downgrade():
    op.execute("GRANT daep_schema_owner TO CURRENT_USER")
    op.execute("DROP TABLE public.requirement_intakes")
    op.execute("REVOKE daep_schema_owner FROM CURRENT_USER")
