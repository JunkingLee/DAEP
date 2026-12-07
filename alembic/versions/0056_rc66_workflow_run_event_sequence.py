"""RC66: persist a deterministic event sequence for Workflow Run audit history."""
from alembic import op

revision = "0056_rc66_workflow_run_event_sequence"
down_revision = "0055_rc65_requirement_analysis_revision_lineage"
branch_labels = None
depends_on = None


def upgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("GRANT daep_schema_owner TO CURRENT_USER")
    op.execute("ALTER TABLE public.workflow_run_events ADD COLUMN IF NOT EXISTS sequence_no BIGINT")
    op.execute("""WITH ranked AS (
        SELECT id, ROW_NUMBER() OVER (
            PARTITION BY tenant_id, workflow_run_id
            ORDER BY created_at,
                CASE WHEN event_type IN ('RUN_STARTED','RUN_BASELINED') THEN 0 ELSE 1 END,
                id
        ) AS event_sequence
        FROM public.workflow_run_events
    )
    UPDATE public.workflow_run_events AS events
       SET sequence_no = ranked.event_sequence
      FROM ranked WHERE events.id = ranked.id
        AND (events.sequence_no IS NULL OR events.sequence_no = 0)""")
    op.execute("ALTER TABLE public.workflow_run_events ALTER COLUMN sequence_no SET DEFAULT 0")
    op.execute("ALTER TABLE public.workflow_run_events ALTER COLUMN sequence_no SET NOT NULL")
    op.execute("""CREATE INDEX IF NOT EXISTS idx_workflow_run_events_sequence
        ON public.workflow_run_events(tenant_id,workflow_run_id,sequence_no)""")
    op.execute("REVOKE daep_schema_owner FROM CURRENT_USER")


def downgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("GRANT daep_schema_owner TO CURRENT_USER")
    op.execute("DROP INDEX IF EXISTS public.idx_workflow_run_events_sequence")
    op.execute("ALTER TABLE public.workflow_run_events DROP COLUMN IF EXISTS sequence_no")
    op.execute("REVOKE daep_schema_owner FROM CURRENT_USER")
