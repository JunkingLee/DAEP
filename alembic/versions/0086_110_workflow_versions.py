"""Immutable project workflow publications and versioned runs."""
from alembic import op

revision = "0086_110_workflow_versions"
down_revision = "0085_110_step_intervention"
branch_labels = depends_on = None


def upgrade():
    op.execute("GRANT daep_schema_owner TO CURRENT_USER")
    op.execute("""CREATE TABLE workflow_versions (
        id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL REFERENCES tenants(id),
        project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
        version_number INTEGER NOT NULL CHECK (version_number > 0),
        snapshot_json TEXT NOT NULL, snapshot_sha256 TEXT NOT NULL,
        published_by TEXT NOT NULL REFERENCES members(id), published_at TEXT NOT NULL,
        UNIQUE (tenant_id,project_id,id),
        UNIQUE (tenant_id,project_id,version_number),
        UNIQUE (tenant_id,project_id,snapshot_sha256)
    )""")
    op.execute("ALTER TABLE workflow_versions ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE workflow_versions FORCE ROW LEVEL SECURITY")
    op.execute("""CREATE POLICY workflow_versions_tenant ON workflow_versions
        USING (public.daep_tenant_visible(tenant_id))
        WITH CHECK (public.daep_tenant_visible(tenant_id) AND EXISTS (
            SELECT 1 FROM projects p WHERE p.id=workflow_versions.project_id
                AND p.tenant_id=workflow_versions.tenant_id))""")
    op.execute("ALTER TABLE workflow_versions OWNER TO daep_schema_owner")
    op.execute("REVOKE UPDATE,DELETE,TRUNCATE ON workflow_versions FROM daep_runtime,daep_privileged_login")
    op.execute("GRANT SELECT,INSERT ON workflow_versions TO daep_runtime,daep_privileged_login")
    op.execute("""ALTER TABLE workflow_runs ADD COLUMN workflow_version_id TEXT,
        ADD CONSTRAINT fk_run_version FOREIGN KEY (tenant_id,project_id,workflow_version_id)
        REFERENCES workflow_versions(tenant_id,project_id,id)""")
    op.execute("""CREATE FUNCTION public.daep_guard_versioned_run() RETURNS trigger
        LANGUAGE plpgsql SET search_path = pg_catalog, public AS $$
        BEGIN
            IF TG_OP = 'UPDATE' AND OLD.workflow_version_id IS NOT NULL AND
                (NEW.workflow_version_id IS DISTINCT FROM OLD.workflow_version_id
                 OR NEW.workflow_snapshot_json IS DISTINCT FROM OLD.workflow_snapshot_json
                 OR NEW.workflow_snapshot_sha256 IS DISTINCT FROM OLD.workflow_snapshot_sha256)
            THEN
                RAISE EXCEPTION 'Published run snapshot is immutable' USING ERRCODE = '23514';
            END IF;
            IF NEW.workflow_version_id IS NOT NULL AND NOT EXISTS (
                SELECT 1 FROM public.workflow_versions v
                WHERE v.id=NEW.workflow_version_id AND v.project_id=NEW.project_id AND v.tenant_id=NEW.tenant_id
                    AND v.snapshot_sha256=NEW.workflow_snapshot_sha256 AND v.snapshot_json=NEW.workflow_snapshot_json
            ) THEN
                RAISE EXCEPTION 'Published workflow version mismatch' USING ERRCODE = '23514';
            END IF;
            RETURN NEW;
        END $$""")
    op.execute("""CREATE TRIGGER guard_versioned_run BEFORE INSERT OR UPDATE OF
        workflow_version_id,workflow_snapshot_json,workflow_snapshot_sha256 ON public.workflow_runs
        FOR EACH ROW EXECUTE FUNCTION public.daep_guard_versioned_run()""")
    op.execute("ALTER FUNCTION public.daep_guard_versioned_run() OWNER TO daep_schema_owner")
    op.execute("""ALTER TABLE workflow_step_interventions ADD COLUMN resume_key TEXT,
        ADD CONSTRAINT uq_step_resume UNIQUE (tenant_id,resume_key)""")
    op.execute("REVOKE daep_schema_owner FROM CURRENT_USER")


def downgrade():
    op.execute("GRANT daep_schema_owner TO CURRENT_USER")
    op.execute("ALTER TABLE workflow_step_interventions DROP COLUMN resume_key")
    op.execute("DROP TRIGGER guard_versioned_run ON public.workflow_runs")
    op.execute("DROP FUNCTION public.daep_guard_versioned_run()")
    op.execute("ALTER TABLE workflow_runs DROP COLUMN workflow_version_id")
    op.execute("DROP TABLE workflow_versions")
    op.execute("REVOKE daep_schema_owner FROM CURRENT_USER")
