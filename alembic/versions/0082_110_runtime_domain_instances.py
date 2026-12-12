"""1.1.0 Phase 1: Workflow Runtime step/gate/review runtime facts."""
from alembic import op

revision = "0082_110_runtime_domain_instances"
down_revision = "0081_rc94_agent_project_binding_approval"
branch_labels = None
depends_on = None


def _secure_runtime_table(table: str, policy: str) -> None:
    op.execute(f"ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE public.{table} FORCE ROW LEVEL SECURITY")
    op.execute(f"DROP POLICY IF EXISTS {policy} ON public.{table}")
    op.execute(f"""CREATE POLICY {policy} ON public.{table}
        USING (public.daep_tenant_visible(tenant_id))
        WITH CHECK (public.daep_tenant_visible(tenant_id))""")
    op.execute(f"GRANT SELECT, INSERT, UPDATE ON public.{table} TO daep_runtime")
    op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON public.{table} TO daep_privileged_login")


def upgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("GRANT daep_schema_owner TO CURRENT_USER")
    op.execute("""CREATE TABLE IF NOT EXISTS public.workflow_step_instances (
        id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL, workflow_run_id TEXT NOT NULL
            REFERENCES public.workflow_runs(id) ON DELETE CASCADE,
        step_key TEXT NOT NULL, step_definition_snapshot_json TEXT NOT NULL,
        status TEXT NOT NULL CHECK (status IN ('PENDING','READY','RUNNING','COMPLETED','REJECTED','FAILED','CANCELLED')),
        attempt_no INTEGER NOT NULL DEFAULT 1 CHECK (attempt_no > 0),
        rework_of_step_instance_id TEXT REFERENCES public.workflow_step_instances(id),
        started_at TEXT, updated_at TEXT NOT NULL, completed_at TEXT,
        UNIQUE (tenant_id, id),
        CHECK (rework_of_step_instance_id IS NULL OR rework_of_step_instance_id <> id)
    )""")
    op.execute("""CREATE INDEX IF NOT EXISTS idx_workflow_step_instances_run
        ON public.workflow_step_instances(tenant_id, workflow_run_id, updated_at, id)""")
    op.execute("""CREATE INDEX IF NOT EXISTS idx_workflow_step_instances_run_active
        ON public.workflow_step_instances(tenant_id, workflow_run_id, status, updated_at DESC)
        WHERE status IN ('PENDING','READY','RUNNING','REJECTED')""")

    op.execute("""CREATE TABLE IF NOT EXISTS public.workflow_gate_instances (
        id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL, workflow_run_id TEXT NOT NULL
            REFERENCES public.workflow_runs(id) ON DELETE CASCADE,
        step_instance_id TEXT REFERENCES public.workflow_step_instances(id) ON DELETE SET NULL,
        gate_key TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'WAITING'
            CHECK (status IN ('WAITING','APPROVED','REJECTED','CANCELLED')),
        approver_snapshot_json TEXT NOT NULL DEFAULT '[]',
        definition_snapshot_json TEXT NOT NULL DEFAULT '{}',
        opened_at TEXT NOT NULL, resolved_at TEXT,
        UNIQUE (tenant_id, id)
    )""")
    op.execute("""CREATE INDEX IF NOT EXISTS idx_workflow_gate_instances_run
        ON public.workflow_gate_instances(tenant_id, workflow_run_id, status, opened_at DESC)""")
    op.execute("""CREATE INDEX IF NOT EXISTS idx_workflow_gate_instances_step
        ON public.workflow_gate_instances(tenant_id, step_instance_id, status)""")

    op.execute("""CREATE TABLE IF NOT EXISTS public.workflow_gate_decisions (
        id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL, gate_instance_id TEXT NOT NULL
            REFERENCES public.workflow_gate_instances(id) ON DELETE CASCADE,
        decision TEXT NOT NULL CHECK (decision IN ('APPROVED','REJECTED','CANCELLED')),
        decided_by_member_id TEXT NOT NULL REFERENCES public.members(id),
        comment TEXT NOT NULL DEFAULT '', idempotency_key TEXT NOT NULL, created_at TEXT NOT NULL,
        UNIQUE (tenant_id, id), UNIQUE (tenant_id, idempotency_key)
    )""")
    op.execute("""CREATE INDEX IF NOT EXISTS idx_workflow_gate_decisions_gate
        ON public.workflow_gate_decisions(tenant_id, gate_instance_id, created_at, id)""")

    op.execute("""CREATE TABLE IF NOT EXISTS public.workflow_artifact_revisions (
        id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL, artifact_id TEXT NOT NULL
            REFERENCES public.workflow_agent_execution_artifacts(id) ON DELETE CASCADE,
        execution_id TEXT NOT NULL REFERENCES public.workflow_agent_executions(id) ON DELETE CASCADE,
        step_instance_id TEXT REFERENCES public.workflow_step_instances(id) ON DELETE SET NULL,
        revision_number INTEGER NOT NULL CHECK (revision_number > 0),
        uri TEXT NOT NULL, commit_sha TEXT, metadata_json TEXT NOT NULL DEFAULT '{}',
        created_at TEXT NOT NULL,
        UNIQUE (tenant_id, id), UNIQUE (tenant_id, artifact_id, revision_number)
    )""")
    op.execute("""CREATE INDEX IF NOT EXISTS idx_workflow_artifact_revisions_artifact
        ON public.workflow_artifact_revisions(tenant_id, artifact_id, revision_number DESC)""")

    op.execute("""CREATE TABLE IF NOT EXISTS public.workflow_agent_artifact_reviews (
        id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL, artifact_revision_id TEXT NOT NULL
            REFERENCES public.workflow_artifact_revisions(id) ON DELETE CASCADE,
        artifact_id TEXT NOT NULL REFERENCES public.workflow_agent_execution_artifacts(id) ON DELETE CASCADE,
        reviewer_member_id TEXT NOT NULL REFERENCES public.members(id),
        decision TEXT NOT NULL CHECK (decision IN ('APPROVED','REJECTED')),
        comment TEXT NOT NULL DEFAULT '', idempotency_key TEXT NOT NULL,
        created_at TEXT NOT NULL,
        UNIQUE (tenant_id, id), UNIQUE (tenant_id, idempotency_key)
    )""")
    op.execute("""CREATE INDEX IF NOT EXISTS idx_workflow_agent_artifact_reviews_revision
        ON public.workflow_agent_artifact_reviews(tenant_id, artifact_revision_id, created_at DESC)""")

    for table, policy in (
        ("workflow_step_instances", "daep_workflow_step_instances_tenant"),
        ("workflow_gate_instances", "daep_workflow_gate_instances_tenant"),
        ("workflow_gate_decisions", "daep_workflow_gate_decisions_tenant"),
        ("workflow_artifact_revisions", "daep_workflow_artifact_revisions_tenant"),
        ("workflow_agent_artifact_reviews", "daep_workflow_agent_artifact_reviews_tenant"),
    ):
        _secure_runtime_table(table, policy)
        op.execute(f"ALTER TABLE public.{table} OWNER TO daep_schema_owner")
    op.execute("REVOKE daep_schema_owner FROM CURRENT_USER")


def downgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("GRANT daep_schema_owner TO CURRENT_USER")
    for table, policy in (
        ("workflow_agent_artifact_reviews", "daep_workflow_agent_artifact_reviews_tenant"),
        ("workflow_artifact_revisions", "daep_workflow_artifact_revisions_tenant"),
        ("workflow_gate_decisions", "daep_workflow_gate_decisions_tenant"),
        ("workflow_gate_instances", "daep_workflow_gate_instances_tenant"),
        ("workflow_step_instances", "daep_workflow_step_instances_tenant"),
    ):
        op.execute(f"DROP POLICY IF EXISTS {policy} ON public.{table}")
        op.execute(f"ALTER TABLE public.{table} NO FORCE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE public.{table} DISABLE ROW LEVEL SECURITY")
        op.execute(f"DROP TABLE IF EXISTS public.{table}")
    op.execute("REVOKE daep_schema_owner FROM CURRENT_USER")
