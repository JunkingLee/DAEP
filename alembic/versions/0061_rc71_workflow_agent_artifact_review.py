"""RC71: add human review state to Agent execution artifacts."""

from alembic import op

revision = "0061_rc71_workflow_agent_artifact_review"
down_revision = "0060_rc70_workflow_agent_execution_artifacts"
branch_labels = None
depends_on = None


def upgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("GRANT daep_schema_owner TO CURRENT_USER")
    op.execute("""
        ALTER TABLE public.workflow_agent_execution_artifacts
        ADD COLUMN IF NOT EXISTS review_status TEXT NOT NULL DEFAULT 'PENDING',
        ADD COLUMN IF NOT EXISTS review_comment TEXT,
        ADD COLUMN IF NOT EXISTS reviewed_by_member_id TEXT REFERENCES public.members(id),
        ADD COLUMN IF NOT EXISTS reviewed_at TEXT
    """)
    op.execute("""
        ALTER TABLE public.workflow_agent_execution_artifacts
        ADD CONSTRAINT workflow_agent_execution_artifacts_review_status_check
        CHECK (review_status IN ('PENDING','APPROVED','REJECTED'))
    """)
    op.execute("""
        CREATE INDEX IF NOT EXISTS idx_workflow_agent_execution_artifacts_review
        ON public.workflow_agent_execution_artifacts(tenant_id, project_id, review_status, created_at DESC)
    """)
    op.execute("GRANT SELECT, INSERT, UPDATE ON public.workflow_agent_execution_artifacts TO daep_runtime")
    op.execute("REVOKE daep_schema_owner FROM CURRENT_USER")


def downgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("GRANT daep_schema_owner TO CURRENT_USER")
    op.execute("DROP INDEX IF EXISTS public.idx_workflow_agent_execution_artifacts_review")
    op.execute("""
        ALTER TABLE public.workflow_agent_execution_artifacts
        DROP CONSTRAINT IF EXISTS workflow_agent_execution_artifacts_review_status_check,
        DROP COLUMN IF EXISTS review_status,
        DROP COLUMN IF EXISTS review_comment,
        DROP COLUMN IF EXISTS reviewed_by_member_id,
        DROP COLUMN IF EXISTS reviewed_at
    """)
    op.execute("REVOKE daep_schema_owner FROM CURRENT_USER")
