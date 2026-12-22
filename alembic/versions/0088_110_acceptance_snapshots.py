"""Append-only pilot acceptance baselines, evidence, and decisions."""
from alembic import op

revision = "0088_110_acceptance_snapshots"
down_revision = "0087_110_requirement_intakes"
branch_labels = depends_on = None

TABLES = ("acceptance_baselines", "acceptance_evidence_manifests", "acceptance_receipts")


def upgrade():
    op.execute("GRANT daep_schema_owner TO CURRENT_USER")
    op.execute("""CREATE TABLE public.acceptance_baselines (
        id TEXT PRIMARY KEY,
        tenant_id TEXT NOT NULL REFERENCES public.tenants(id),
        project_id TEXT NOT NULL REFERENCES public.projects(id),
        requirement_id TEXT NOT NULL REFERENCES public.requirements(id),
        generation INTEGER NOT NULL CHECK (generation > 0),
        manifest JSONB NOT NULL,
        confirmed_by TEXT NOT NULL REFERENCES public.members(id),
        confirmed_at TEXT NOT NULL,
        UNIQUE (tenant_id, project_id, requirement_id, generation),
        UNIQUE (tenant_id, project_id, requirement_id, id)
    )""")
    op.execute("""CREATE TABLE public.acceptance_evidence_manifests (
        tenant_id TEXT NOT NULL, project_id TEXT NOT NULL, requirement_id TEXT NOT NULL,
        baseline_id TEXT NOT NULL, basis_sha256 TEXT NOT NULL,
        generation INTEGER NOT NULL CHECK (generation > 0),
        manifest JSONB NOT NULL,
        imported_by TEXT NOT NULL REFERENCES public.members(id),
        imported_at TEXT NOT NULL,
        PRIMARY KEY (tenant_id, project_id, requirement_id, baseline_id, basis_sha256, generation),
        FOREIGN KEY (tenant_id, project_id, requirement_id, baseline_id)
           REFERENCES public.acceptance_baselines(tenant_id, project_id, requirement_id, id)
    )""")
    op.execute("""CREATE TABLE public.acceptance_receipts (
        tenant_id TEXT NOT NULL, project_id TEXT NOT NULL, requirement_id TEXT NOT NULL,
        baseline_id TEXT NOT NULL, snapshot_sha256 TEXT NOT NULL,
        decision TEXT NOT NULL CHECK (decision IN ('APPROVE','REJECT')),
        request_sha256 TEXT NOT NULL, snapshot JSONB NOT NULL,
        event_id TEXT NOT NULL UNIQUE REFERENCES public.events(id),
        decided_by TEXT NOT NULL REFERENCES public.members(id),
        decided_at TEXT NOT NULL,
        PRIMARY KEY (tenant_id, project_id, requirement_id, snapshot_sha256, decision),
        FOREIGN KEY (tenant_id, project_id, requirement_id, baseline_id)
           REFERENCES public.acceptance_baselines(tenant_id, project_id, requirement_id, id)
    )""")
    op.execute("""CREATE FUNCTION public.daep_prevent_acceptance_record_change() RETURNS trigger
        LANGUAGE plpgsql SET search_path = pg_catalog, public AS $$
        BEGIN
            RAISE EXCEPTION 'Acceptance records are append-only' USING ERRCODE = '23514';
        END $$""")
    op.execute("ALTER FUNCTION public.daep_prevent_acceptance_record_change() OWNER TO daep_schema_owner")
    for table in TABLES:
        op.execute(f"ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE public.{table} FORCE ROW LEVEL SECURITY")
        op.execute(f"""CREATE POLICY {table}_tenant ON public.{table}
            USING (public.daep_tenant_visible(tenant_id))
            WITH CHECK (public.daep_tenant_visible(tenant_id) AND EXISTS (
                SELECT 1 FROM public.requirements r JOIN public.projects p ON p.id=r.project_id
                WHERE r.id={table}.requirement_id AND p.id={table}.project_id
                  AND p.tenant_id={table}.tenant_id AND p.status='ACTIVE'))""")
        op.execute(f"""CREATE TRIGGER {table}_immutable BEFORE UPDATE OR DELETE OR TRUNCATE
            ON public.{table} FOR EACH STATEMENT EXECUTE FUNCTION public.daep_prevent_acceptance_record_change()""")
        op.execute(f"ALTER TABLE public.{table} OWNER TO daep_schema_owner")
        op.execute(f"GRANT SELECT,INSERT ON public.{table} TO daep_runtime,daep_privileged_login")
    op.execute("REVOKE daep_schema_owner FROM CURRENT_USER")


def downgrade():
    op.execute("GRANT daep_schema_owner TO CURRENT_USER")
    op.execute("SET LOCAL row_security = off")
    op.execute("""DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM public.acceptance_baselines) THEN
                RAISE EXCEPTION 'Cannot downgrade after versioned acceptance is enabled';
            END IF;
        END $$""")
    for table in reversed(TABLES):
        op.execute(f"DROP TABLE public.{table}")
    op.execute("DROP FUNCTION public.daep_prevent_acceptance_record_change()")
    op.execute("REVOKE daep_schema_owner FROM CURRENT_USER")
