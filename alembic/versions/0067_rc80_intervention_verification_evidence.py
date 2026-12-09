"""RC80: persist human verification evidence for intervention closure."""
from alembic import op
revision = "0067_rc80_intervention_verification_evidence"
down_revision = "0066_rc79_workflow_intervention_root_cause"
branch_labels = None
depends_on = None
def upgrade():
    if op.get_bind().dialect.name != "postgresql": return
    op.execute("GRANT daep_schema_owner TO CURRENT_USER")
    op.execute("ALTER TABLE public.workflow_agent_executions ADD COLUMN IF NOT EXISTS intervention_verification_evidence TEXT")
    op.execute("GRANT SELECT, UPDATE ON public.workflow_agent_executions TO daep_runtime")
    op.execute("REVOKE daep_schema_owner FROM CURRENT_USER")
def downgrade():
    if op.get_bind().dialect.name != "postgresql": return
    op.execute("GRANT daep_schema_owner TO CURRENT_USER")
    op.execute("ALTER TABLE public.workflow_agent_executions DROP COLUMN IF EXISTS intervention_verification_evidence")
    op.execute("REVOKE daep_schema_owner FROM CURRENT_USER")
