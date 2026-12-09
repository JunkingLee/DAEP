"""RC86: quarantine expired execution leases pending human Runtime stop confirmation."""
from alembic import op

revision = "0073_rc86_workflow_lease_recovery"
down_revision = "0072_rc85_workflow_worker_security"
branch_labels = None
depends_on = None


def upgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("GRANT daep_schema_owner TO CURRENT_USER")
    op.execute("""
        ALTER TABLE public.workflow_agent_executions
        ADD COLUMN IF NOT EXISTS lease_recovery_state TEXT NOT NULL DEFAULT 'NONE'
    """)
    op.execute("ALTER TABLE public.workflow_agent_executions ADD COLUMN IF NOT EXISTS lease_recovery_detected_at TEXT")
    op.execute("ALTER TABLE public.workflow_agent_executions ADD COLUMN IF NOT EXISTS lease_recovery_resolved_at TEXT")
    op.execute("ALTER TABLE public.workflow_agent_executions ADD COLUMN IF NOT EXISTS lease_recovery_resolved_by TEXT")
    op.execute("ALTER TABLE public.workflow_agent_executions ADD COLUMN IF NOT EXISTS lease_recovery_note TEXT")
    op.execute("""
        CREATE INDEX IF NOT EXISTS idx_workflow_execution_lease_recovery
        ON public.workflow_agent_executions(tenant_id,project_id,lease_recovery_state,lease_expires_at)
    """)
    op.execute("REVOKE daep_schema_owner FROM CURRENT_USER")


def downgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("GRANT daep_schema_owner TO CURRENT_USER")
    op.execute("DROP INDEX IF EXISTS public.idx_workflow_execution_lease_recovery")
    op.execute("ALTER TABLE public.workflow_agent_executions DROP COLUMN IF EXISTS lease_recovery_note")
    op.execute("ALTER TABLE public.workflow_agent_executions DROP COLUMN IF EXISTS lease_recovery_resolved_by")
    op.execute("ALTER TABLE public.workflow_agent_executions DROP COLUMN IF EXISTS lease_recovery_resolved_at")
    op.execute("ALTER TABLE public.workflow_agent_executions DROP COLUMN IF EXISTS lease_recovery_detected_at")
    op.execute("ALTER TABLE public.workflow_agent_executions DROP COLUMN IF EXISTS lease_recovery_state")
    op.execute("REVOKE daep_schema_owner FROM CURRENT_USER")
