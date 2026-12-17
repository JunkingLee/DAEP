"""Record explicit manual rework for task Artifact Versions without changing Runs."""
from alembic import op

revision = "0088_110_manual_artifact_rework"
down_revision = "0087_110_requirement_intakes"
branch_labels = depends_on = None

TABLES = ("artifact_manual_reworks", "artifact_manual_rework_deliveries")


def upgrade():
    op.execute("GRANT daep_schema_owner TO CURRENT_USER")
    op.execute("""CREATE TABLE public.artifact_manual_reworks (
        id TEXT PRIMARY KEY,
        tenant_id TEXT NOT NULL REFERENCES public.tenants(id),
        project_id TEXT NOT NULL REFERENCES public.projects(id),
        task_id TEXT NOT NULL REFERENCES public.tasks(id),
        run_id TEXT NOT NULL REFERENCES public.workflow_runs(id),
        source_version_id TEXT NOT NULL UNIQUE REFERENCES public.artifact_versions(id),
        source_review_event_id TEXT NOT NULL UNIQUE REFERENCES public.events(id),
        source_review_reason TEXT NOT NULL,
        source_reviewed_by TEXT NOT NULL REFERENCES public.members(id),
        source_reviewed_at TEXT NOT NULL,
        responsible_member_id TEXT NOT NULL REFERENCES public.members(id),
        opened_by TEXT NOT NULL REFERENCES public.members(id),
        opened_at TEXT NOT NULL,
        UNIQUE (id, tenant_id, project_id, task_id)
    )""")
    op.execute("""CREATE TABLE public.artifact_manual_rework_deliveries (
        rework_id TEXT PRIMARY KEY,
        tenant_id TEXT NOT NULL,
        project_id TEXT NOT NULL,
        task_id TEXT NOT NULL,
        replacement_version_id TEXT NOT NULL UNIQUE REFERENCES public.artifact_versions(id),
        linked_at TEXT NOT NULL,
        FOREIGN KEY (rework_id, tenant_id, project_id, task_id)
            REFERENCES public.artifact_manual_reworks(id, tenant_id, project_id, task_id)
    )""")
    op.execute("""CREATE INDEX artifact_manual_reworks_task_scope
        ON public.artifact_manual_reworks(tenant_id,project_id,task_id,opened_at)""")
    op.execute("""CREATE INDEX artifact_manual_reworks_run_scope
        ON public.artifact_manual_reworks(tenant_id,project_id,run_id,opened_at)""")
    op.execute("""CREATE FUNCTION public.daep_guard_manual_rework_history() RETURNS trigger
        LANGUAGE plpgsql SET search_path = pg_catalog, public AS $$
        BEGIN
            RAISE EXCEPTION 'Manual rework history is append-only' USING ERRCODE = '23514';
        END $$""")
    op.execute("ALTER FUNCTION public.daep_guard_manual_rework_history() OWNER TO daep_schema_owner")
    for table in TABLES:
        op.execute(f"ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE public.{table} FORCE ROW LEVEL SECURITY")
        op.execute(f"""CREATE POLICY {table}_tenant ON public.{table}
            USING (public.daep_tenant_visible(tenant_id))
            WITH CHECK (public.daep_tenant_visible(tenant_id) AND EXISTS (
                SELECT 1 FROM public.tasks t JOIN public.requirements r ON r.id=t.requirement_id
                JOIN public.projects p ON p.id=r.project_id
                WHERE t.id={table}.task_id AND p.id={table}.project_id
                    AND p.tenant_id={table}.tenant_id AND p.status='ACTIVE'))""")
        op.execute(f"""CREATE TRIGGER {table}_immutable BEFORE UPDATE OR DELETE OR TRUNCATE
            ON public.{table} FOR EACH STATEMENT EXECUTE FUNCTION public.daep_guard_manual_rework_history()""")
        op.execute(f"ALTER TABLE public.{table} OWNER TO daep_schema_owner")
        op.execute(f"GRANT SELECT,INSERT ON public.{table} TO daep_runtime,daep_privileged_login")
    op.execute("REVOKE daep_schema_owner FROM CURRENT_USER")


def downgrade():
    op.execute("GRANT daep_schema_owner TO CURRENT_USER")
    op.execute("SET LOCAL row_security = off")
    op.execute("""DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM public.artifact_manual_reworks) THEN
                RAISE EXCEPTION 'Cannot downgrade with retained manual rework history';
            END IF;
        END $$""")
    for table in reversed(TABLES):
        op.execute(f"DROP TABLE public.{table}")
    op.execute("DROP FUNCTION public.daep_guard_manual_rework_history()")
    op.execute("REVOKE daep_schema_owner FROM CURRENT_USER")
