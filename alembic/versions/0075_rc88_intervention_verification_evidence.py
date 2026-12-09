"""RC88: persist human verification evidence for intervention closure."""
from alembic import op

revision = "0075_rc88_intervention_verification_evidence"
down_revision = "0074_rc87_workflow_worker_heartbeat_history"
branch_labels = None
depends_on = None


def upgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("GRANT daep_schema_owner TO CURRENT_USER")
    op.execute("""
        ALTER TABLE public.workflow_agent_executions
        ADD COLUMN IF NOT EXISTS intervention_verification_evidence TEXT
    """)
    op.execute("GRANT SELECT, UPDATE ON public.workflow_agent_executions TO daep_runtime")
    op.execute("REVOKE daep_schema_owner FROM CURRENT_USER")


def downgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("GRANT daep_schema_owner TO CURRENT_USER")
    op.execute("""
        ALTER TABLE public.workflow_agent_executions
        DROP COLUMN IF EXISTS intervention_verification_evidence
    """)
    op.execute("REVOKE daep_schema_owner FROM CURRENT_USER")
