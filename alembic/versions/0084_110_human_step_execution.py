"""1.1.0 Human Step execution runtime."""

from alembic import op
import sqlalchemy as sa

revision = "0084_110_human_step_execution"
down_revision = "0083_110_execution_step_binding"
branch_labels = None
depends_on = None


def upgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("GRANT daep_schema_owner TO CURRENT_USER")
    op.create_table(
        "workflow_human_step_executions",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column("tenant_id", sa.Text(), nullable=False),
        sa.Column("workflow_run_id", sa.Text(), nullable=False),
        sa.Column("step_instance_id", sa.Text(), nullable=False),
        sa.Column("actor_member_id", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("outcome", sa.Text()),
        sa.Column("idempotency_key", sa.Text(), nullable=False),
        sa.Column("started_at", sa.Text(), nullable=False),
        sa.Column("updated_at", sa.Text(), nullable=False),
        sa.Column("completed_at", sa.Text()),
        sa.ForeignKeyConstraint(["workflow_run_id"], ["workflow_runs.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["step_instance_id"], ["workflow_step_instances.id"], ondelete="CASCADE"),
        sa.CheckConstraint("status IN ('RUNNING','COMPLETED','FAILED','CANCELLED')", name="ck_workflow_human_exec_status"),
        sa.CheckConstraint("outcome IS NULL OR outcome IN ('COMPLETED','FAILED','CANCELLED')", name="ck_workflow_human_exec_outcome"),
        sa.UniqueConstraint("tenant_id","step_instance_id","idempotency_key", name="uq_workflow_human_exec_idem"),
    )
    op.create_index("idx_workflow_human_exec_run", "workflow_human_step_executions",
                    ["tenant_id","workflow_run_id","step_instance_id","updated_at"])
    op.execute("ALTER TABLE workflow_human_step_executions ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE workflow_human_step_executions FORCE ROW LEVEL SECURITY")
    op.execute("CREATE POLICY daep_workflow_human_step_executions_tenant ON public.workflow_human_step_executions USING (public.daep_tenant_visible(tenant_id)) WITH CHECK (public.daep_tenant_visible(tenant_id))")
    op.execute("GRANT SELECT,INSERT,UPDATE ON public.workflow_human_step_executions TO daep_runtime")
    op.execute("GRANT SELECT,INSERT,UPDATE,DELETE ON public.workflow_human_step_executions TO daep_privileged_login")
    op.execute("ALTER TABLE public.workflow_human_step_executions OWNER TO daep_schema_owner")
    op.execute("REVOKE daep_schema_owner FROM CURRENT_USER")


def downgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("GRANT daep_schema_owner TO CURRENT_USER")
    op.execute("DROP POLICY IF EXISTS daep_workflow_human_step_executions_tenant ON public.workflow_human_step_executions")
    op.drop_table("workflow_human_step_executions")
    op.execute("REVOKE daep_schema_owner FROM CURRENT_USER")
