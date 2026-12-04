"""RC62: versioned, tenant-scoped custom Workflow templates."""

from alembic import op

revision = "0052_rc62_workflow_templates"
down_revision = "0051_rc61_agent_identity_scope"
branch_labels = None
depends_on = None


def upgrade():
    if op.get_bind().dialect.name != "postgresql":
        return

    op.execute("""
        CREATE TABLE IF NOT EXISTS public.workflow_templates (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            owner_member_id TEXT NOT NULL REFERENCES public.members(id),
            name TEXT NOT NULL,
            description TEXT NOT NULL DEFAULT '',
            category TEXT NOT NULL DEFAULT 'custom',
            visibility TEXT NOT NULL DEFAULT 'PRIVATE'
                CHECK (visibility IN ('PRIVATE', 'TENANT')),
            schema_version INTEGER NOT NULL DEFAULT 1 CHECK (schema_version = 1),
            template_version INTEGER NOT NULL DEFAULT 1 CHECK (template_version > 0),
            payload TEXT NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            deleted_at TEXT
        )
    """)
    op.execute("""
        CREATE INDEX IF NOT EXISTS idx_workflow_templates_tenant_visibility
        ON public.workflow_templates(tenant_id, visibility, updated_at DESC)
    """)
    op.execute("""
        CREATE INDEX IF NOT EXISTS idx_workflow_templates_owner
        ON public.workflow_templates(tenant_id, owner_member_id, updated_at DESC)
    """)
    op.execute("ALTER TABLE public.workflow_templates ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE public.workflow_templates FORCE ROW LEVEL SECURITY")
    op.execute("DROP POLICY IF EXISTS daep_workflow_templates_tenant ON public.workflow_templates")
    op.execute("""
        CREATE POLICY daep_workflow_templates_tenant ON public.workflow_templates
        USING (public.daep_tenant_visible(tenant_id))
        WITH CHECK (public.daep_tenant_visible(tenant_id))
    """)


def downgrade():
    if op.get_bind().dialect.name != "postgresql":
        return

    op.execute("DROP POLICY IF EXISTS daep_workflow_templates_tenant ON public.workflow_templates")
    op.execute("ALTER TABLE public.workflow_templates NO FORCE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE public.workflow_templates DISABLE ROW LEVEL SECURITY")
    op.execute("DROP TABLE IF EXISTS public.workflow_templates")
