"""RC79: add structured intervention root cause and SDLC feedback."""

from alembic import op

revision = "0066_rc79_workflow_intervention_root_cause"
down_revision = "0065_rc78_workflow_agent_intervention_lifecycle"
branch_labels = None
depends_on = None


def upgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("GRANT daep_schema_owner TO CURRENT_USER")
    op.execute("""
        ALTER TABLE public.workflow_agent_executions
        ADD COLUMN IF NOT EXISTS intervention_root_cause_category TEXT
    """)
    op.execute("""
        ALTER TABLE public.workflow_agent_executions
        ADD COLUMN IF NOT EXISTS intervention_root_cause_note TEXT
    """)
    op.execute("""
        ALTER TABLE public.workflow_agent_executions
        ADD COLUMN IF NOT EXISTS intervention_corrective_action TEXT
    """)
    op.execute("""
        ALTER TABLE public.workflow_agent_executions
        ADD COLUMN IF NOT EXISTS intervention_feedback_stage_key TEXT
    """)
    op.execute("GRANT SELECT, UPDATE ON public.workflow_agent_executions TO daep_runtime")
    op.execute("REVOKE daep_schema_owner FROM CURRENT_USER")


def downgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("GRANT daep_schema_owner TO CURRENT_USER")
    op.execute("""
        ALTER TABLE public.workflow_agent_executions
        DROP COLUMN IF EXISTS intervention_feedback_stage_key,
        DROP COLUMN IF EXISTS intervention_corrective_action,
        DROP COLUMN IF EXISTS intervention_root_cause_note,
        DROP COLUMN IF EXISTS intervention_root_cause_category
    """)
    op.execute("REVOKE daep_schema_owner FROM CURRENT_USER")
