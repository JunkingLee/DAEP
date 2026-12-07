"""RC63: persist tenant-scoped Workflow Agent execution records and audit events."""

from alembic import op

revision = "0053_rc63_workflow_agent_executions"
down_revision = "0052_rc62_workflow_templates"
branch_labels = None
depends_on = None


def upgrade():
    if op.get_bind().dialect.name != "postgresql":
        return

    op.execute("""
        CREATE TABLE IF NOT EXISTS public.workflow_agent_executions (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            project_id TEXT NOT NULL REFERENCES public.projects(id),
            task_id TEXT NOT NULL REFERENCES public.tasks(id),
            workflow_run_id TEXT NOT NULL,
            stage_key TEXT NOT NULL,
            profile_key TEXT NOT NULL,
            initiated_by_member_id TEXT NOT NULL REFERENCES public.members(id),
            idempotency_key TEXT NOT NULL,
            status TEXT NOT NULL CHECK (status IN ('PLANNED','DRY_RUN','FAILED','CANCELLED')),
            timeout_seconds INTEGER NOT NULL CHECK (timeout_seconds BETWEEN 30 AND 86400),
            max_retries INTEGER NOT NULL CHECK (max_retries BETWEEN 0 AND 5),
            retry_delay_seconds INTEGER NOT NULL CHECK (retry_delay_seconds BETWEEN 1 AND 3600),
            result_json TEXT NOT NULL DEFAULT '{}',
            failure_code TEXT,
            failure_message TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            UNIQUE (tenant_id, idempotency_key)
        )
    """)
    op.execute("""
        CREATE INDEX IF NOT EXISTS idx_workflow_agent_executions_task
        ON public.workflow_agent_executions(tenant_id, project_id, task_id, created_at DESC)
    """)
    op.execute("""
        CREATE TABLE IF NOT EXISTS public.workflow_agent_execution_events (
            id TEXT PRIMARY KEY,
            execution_id TEXT NOT NULL REFERENCES public.workflow_agent_executions(id),
            tenant_id TEXT NOT NULL,
            event_type TEXT NOT NULL,
            actor_member_id TEXT NOT NULL REFERENCES public.members(id),
            payload_json TEXT NOT NULL,
            created_at TEXT NOT NULL
        )
    """)
    op.execute("""
        CREATE INDEX IF NOT EXISTS idx_workflow_agent_execution_events_run
        ON public.workflow_agent_execution_events(tenant_id, execution_id, created_at)
    """)
    for table, policy in (
        ("workflow_agent_executions", "daep_workflow_agent_executions_tenant"),
        ("workflow_agent_execution_events", "daep_workflow_agent_execution_events_tenant"),
    ):
        op.execute(f"ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE public.{table} FORCE ROW LEVEL SECURITY")
        op.execute(f"DROP POLICY IF EXISTS {policy} ON public.{table}")
        op.execute(f"""
            CREATE POLICY {policy} ON public.{table}
            USING (public.daep_tenant_visible(tenant_id))
            WITH CHECK (public.daep_tenant_visible(tenant_id))
        """)
        op.execute(f"GRANT SELECT, INSERT, UPDATE ON public.{table} TO daep_runtime")
        op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON public.{table} TO daep_privileged_login")

    # RC53 ran before later migrations. Transfer every public table/sequence
    # here so the final schema remains owned by the dedicated NOLOGIN role.
    op.execute("GRANT daep_schema_owner TO CURRENT_USER")
    op.execute("""
        DO $daep_owner_transfer$
        DECLARE item record;
        BEGIN
            FOR item IN
                SELECT tablename FROM pg_tables WHERE schemaname = 'public'
            LOOP
                EXECUTE format(
                    'ALTER TABLE public.%I OWNER TO daep_schema_owner',
                    item.tablename
                );
            END LOOP;

            FOR item IN
                SELECT sequencename FROM pg_sequences WHERE schemaname = 'public'
            LOOP
                EXECUTE format(
                    'ALTER SEQUENCE public.%I OWNER TO daep_schema_owner',
                    item.sequencename
                );
            END LOOP;
        END $daep_owner_transfer$;
    """)
    op.execute("REVOKE daep_schema_owner FROM CURRENT_USER")


def downgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    for table, policy in (
        ("workflow_agent_execution_events", "daep_workflow_agent_execution_events_tenant"),
        ("workflow_agent_executions", "daep_workflow_agent_executions_tenant"),
    ):
        op.execute(f"DROP POLICY IF EXISTS {policy} ON public.{table}")
        op.execute(f"ALTER TABLE public.{table} NO FORCE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE public.{table} DISABLE ROW LEVEL SECURITY")
        op.execute(f"DROP TABLE IF EXISTS public.{table}")
