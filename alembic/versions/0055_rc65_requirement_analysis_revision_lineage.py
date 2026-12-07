"""RC65: link requirement analysis revisions into immutable reviewable lineages."""
from alembic import op

revision = "0055_rc65_requirement_analysis_revision_lineage"
down_revision = "0054_rc64_requirement_analysis_and_workflow_runs"
branch_labels = None
depends_on = None


def upgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("GRANT daep_schema_owner TO CURRENT_USER")
    op.execute("ALTER TABLE public.requirement_analyses ADD COLUMN IF NOT EXISTS root_analysis_id TEXT")
    op.execute("ALTER TABLE public.requirement_analyses ADD COLUMN IF NOT EXISTS supersedes_analysis_id TEXT")
    op.execute("UPDATE public.requirement_analyses SET root_analysis_id=id WHERE root_analysis_id IS NULL OR root_analysis_id=''")
    op.execute("""CREATE UNIQUE INDEX IF NOT EXISTS uq_requirement_analysis_revision
        ON public.requirement_analyses(tenant_id,root_analysis_id,version)""")
    op.execute("""CREATE UNIQUE INDEX IF NOT EXISTS uq_requirement_analysis_successor
        ON public.requirement_analyses(tenant_id,supersedes_analysis_id)
        WHERE supersedes_analysis_id IS NOT NULL""")
    op.execute("REVOKE daep_schema_owner FROM CURRENT_USER")


def downgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("GRANT daep_schema_owner TO CURRENT_USER")
    op.execute("DROP INDEX IF EXISTS public.uq_requirement_analysis_successor")
    op.execute("DROP INDEX IF EXISTS public.uq_requirement_analysis_revision")
    op.execute("ALTER TABLE public.requirement_analyses DROP COLUMN IF EXISTS supersedes_analysis_id")
    op.execute("ALTER TABLE public.requirement_analyses DROP COLUMN IF EXISTS root_analysis_id")
    op.execute("REVOKE daep_schema_owner FROM CURRENT_USER")
