"""RC81: add retryable TAPD synchronization state to SDLC feedback items."""

from alembic import op

revision = "0068_rc81_tapd_feedback_sync"
down_revision = "0067_rc80_sdlc_feedback_items"
branch_labels = None
depends_on = None


def upgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("GRANT daep_schema_owner TO CURRENT_USER")
    op.execute("""
        ALTER TABLE public.workflow_sdlc_feedback_items
            ADD COLUMN IF NOT EXISTS tapd_sync_status TEXT NOT NULL DEFAULT 'NOT_CONFIGURED',
            ADD COLUMN IF NOT EXISTS tapd_bug_id TEXT,
            ADD COLUMN IF NOT EXISTS tapd_bug_url TEXT,
            ADD COLUMN IF NOT EXISTS tapd_attempts INTEGER NOT NULL DEFAULT 0,
            ADD COLUMN IF NOT EXISTS tapd_next_attempt_at TEXT,
            ADD COLUMN IF NOT EXISTS tapd_last_error TEXT,
            ADD COLUMN IF NOT EXISTS tapd_synced_at TEXT
    """)
    op.execute("""
        CREATE INDEX IF NOT EXISTS idx_workflow_sdlc_feedback_tapd_dispatch
        ON public.workflow_sdlc_feedback_items(tapd_sync_status, tapd_next_attempt_at, created_at)
    """)
    op.execute("REVOKE daep_schema_owner FROM CURRENT_USER")


def downgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("GRANT daep_schema_owner TO CURRENT_USER")
    op.execute("DROP INDEX IF EXISTS public.idx_workflow_sdlc_feedback_tapd_dispatch")
    op.execute("""
        ALTER TABLE public.workflow_sdlc_feedback_items
            DROP COLUMN IF EXISTS tapd_sync_status,
            DROP COLUMN IF EXISTS tapd_bug_id,
            DROP COLUMN IF EXISTS tapd_bug_url,
            DROP COLUMN IF EXISTS tapd_attempts,
            DROP COLUMN IF EXISTS tapd_next_attempt_at,
            DROP COLUMN IF EXISTS tapd_last_error,
            DROP COLUMN IF EXISTS tapd_synced_at
    """)
    op.execute("REVOKE daep_schema_owner FROM CURRENT_USER")
