"""RC89: add SHA-256 integrity fingerprints to immutable Workflow Run snapshots."""
from alembic import op

revision = "0076_rc89_workflow_run_snapshot_integrity"
down_revision = "0075_rc88_intervention_verification_evidence"
branch_labels = None
depends_on = None


def upgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("GRANT daep_schema_owner TO CURRENT_USER")
    op.execute("ALTER TABLE public.workflow_runs ADD COLUMN IF NOT EXISTS workflow_snapshot_sha256 TEXT")
    op.execute("REVOKE daep_schema_owner FROM CURRENT_USER")


def downgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("GRANT daep_schema_owner TO CURRENT_USER")
    op.execute("ALTER TABLE public.workflow_runs DROP COLUMN IF EXISTS workflow_snapshot_sha256")
    op.execute("REVOKE daep_schema_owner FROM CURRENT_USER")
