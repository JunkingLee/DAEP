"""RC58: enforce tenant/project/task/artifact consistency for regressions."""

from alembic import op

revision = "0048_rc58_task_regression_scope"
down_revision = "0047_rc57_task_regressions"
branch_labels = None
depends_on = None


def upgrade():
    if op.get_bind().dialect.name != "postgresql":
        return

    # RLS scopes the regression row by tenant_id. This trigger additionally
    # ensures that its project, task, failed artifact, risk and evidence all
    # belong to that same tenant and task. It runs as the invoking role, so
    # parent-row lookups remain subject to their own RLS policies.
    op.execute("""
        CREATE OR REPLACE FUNCTION public.daep_validate_task_regression_scope()
        RETURNS trigger
        LANGUAGE plpgsql
        SET search_path = pg_catalog, public
        AS $$
        DECLARE
            task_project_id text;
            related_tenant_id text;
            related_task_id text;
            related_project_id text;
        BEGIN
            SELECT p.tenant_id
              INTO related_tenant_id
              FROM public.projects p
             WHERE p.id = NEW.project_id;

            IF NOT FOUND OR related_tenant_id <> NEW.tenant_id THEN
                RAISE EXCEPTION 'Task regression project does not belong to tenant'
                    USING ERRCODE = '23514';
            END IF;

            SELECT r.project_id
              INTO task_project_id
              FROM public.tasks t
              JOIN public.requirements r ON r.id = t.requirement_id
             WHERE t.id = NEW.task_id;

            IF NOT FOUND OR task_project_id <> NEW.project_id THEN
                RAISE EXCEPTION 'Task regression task does not belong to project'
                    USING ERRCODE = '23514';
            END IF;

            SELECT av.tenant_id, av.task_id
              INTO related_tenant_id, related_task_id
              FROM public.artifact_versions av
             WHERE av.id = NEW.failed_artifact_version_id;

            IF NOT FOUND OR related_tenant_id <> NEW.tenant_id
               OR related_task_id <> NEW.task_id THEN
                RAISE EXCEPTION 'Failed artifact version does not belong to regression task and tenant'
                    USING ERRCODE = '23514';
            END IF;

            IF NEW.risk_id IS NOT NULL THEN
                SELECT re.tenant_id, re.project_id, re.task_id
                  INTO related_tenant_id, related_project_id, related_task_id
                  FROM public.project_risk_events re
                 WHERE re.id = NEW.risk_id;

                IF NOT FOUND OR related_tenant_id <> NEW.tenant_id
                   OR related_project_id <> NEW.project_id
                   OR related_task_id <> NEW.task_id THEN
                    RAISE EXCEPTION 'Task regression risk does not belong to regression task and tenant'
                        USING ERRCODE = '23514';
                END IF;
            END IF;

            IF NEW.evidence_artifact_version_id IS NOT NULL THEN
                SELECT av.tenant_id, av.task_id
                  INTO related_tenant_id, related_task_id
                  FROM public.artifact_versions av
                 WHERE av.id = NEW.evidence_artifact_version_id;

                IF NOT FOUND OR related_tenant_id <> NEW.tenant_id
                   OR related_task_id <> NEW.task_id THEN
                    RAISE EXCEPTION 'Regression evidence does not belong to regression task and tenant'
                        USING ERRCODE = '23514';
                END IF;
            END IF;

            RETURN NEW;
        END;
        $$;
    """)
    op.execute("""
        CREATE TRIGGER daep_task_regression_scope_guard
        BEFORE INSERT OR UPDATE OF tenant_id, project_id, task_id,
            failed_artifact_version_id, risk_id, evidence_artifact_version_id
        ON public.task_regressions
        FOR EACH ROW
        EXECUTE FUNCTION public.daep_validate_task_regression_scope()
    """)
    op.execute("""
        REVOKE ALL ON FUNCTION public.daep_validate_task_regression_scope() FROM PUBLIC
    """)
    op.execute("""
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'daep_runtime') THEN
                GRANT EXECUTE ON FUNCTION public.daep_validate_task_regression_scope() TO daep_runtime;
            END IF;
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'daep_privileged_login') THEN
                GRANT EXECUTE ON FUNCTION public.daep_validate_task_regression_scope() TO daep_privileged_login;
            END IF;
        END
        $$;
    """)

    # RC57 created this table after the common runtime table grants were
    # established. Grant only the normal DML surface needed by the API roles;
    # row visibility and writes remain constrained by FORCE RLS.
    op.execute("""
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'daep_runtime') THEN
                GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE public.task_regressions TO daep_runtime;
            END IF;
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'daep_privileged_login') THEN
                GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE public.task_regressions TO daep_privileged_login;
            END IF;
        END
        $$;
    """)


def downgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("DROP TRIGGER IF EXISTS daep_task_regression_scope_guard ON public.task_regressions")
    op.execute("DROP FUNCTION IF EXISTS public.daep_validate_task_regression_scope()")
