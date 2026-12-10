"""RC92: normalize ownership of workflow worker registry tables.

The tables were introduced by earlier migrations without explicitly changing
their owner. Keep ownership aligned with the dedicated NOLOGIN schema role.
"""
from alembic import op

revision = "0079_rc92_workflow_worker_schema_owner"
down_revision = "0078_rc91_gitlab_engineering_evidence"
branch_labels = None
depends_on = None

TABLES = (
    "workflow_workers",
    "workflow_worker_events",
    "workflow_worker_heartbeat_samples",
)


def upgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("GRANT daep_schema_owner TO CURRENT_USER")
    for table in TABLES:
        op.execute(f"ALTER TABLE public.{table} OWNER TO daep_schema_owner")
    op.execute("REVOKE daep_schema_owner FROM CURRENT_USER")


def downgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("GRANT daep_schema_owner TO CURRENT_USER")
    for table in TABLES:
        op.execute(f"ALTER TABLE public.{table} OWNER TO CURRENT_USER")
    op.execute("REVOKE daep_schema_owner FROM CURRENT_USER")
