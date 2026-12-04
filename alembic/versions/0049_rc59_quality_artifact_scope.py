"""RC59: enforce tenant/project/task consistency for artifacts and quality risks."""

from alembic import op

revision = "0049_rc59_quality_artifact_scope"
down_revision = "0048_rc58_task_regression_scope"
branch_labels = None
depends_on = None


def _install_guard(function_name, trigger_name, table_name, columns, body):
    op.execute(f"""
        CREATE OR REPLACE FUNCTION public.{function_name}()
        RETURNS trigger
        LANGUAGE plpgsql
        SET search_path = pg_catalog, public
        AS $$
        DECLARE
            related_tenant_id text;
            related_task_id text;
            related_project_id text;
            related_owner_member_id text;
        BEGIN
            {body}
            RETURN NEW;
        END;
        $$
    """)
    op.execute(f"""
        CREATE TRIGGER {trigger_name}
        BEFORE INSERT OR UPDATE OF {columns}
        ON public.{table_name}
        FOR EACH ROW
        EXECUTE FUNCTION public.{function_name}()
    """)
    op.execute(f"REVOKE ALL ON FUNCTION public.{function_name}() FROM PUBLIC")
    op.execute(f"""
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'daep_runtime') THEN
                GRANT EXECUTE ON FUNCTION public.{function_name}() TO daep_runtime;
            END IF;
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'daep_privileged_login') THEN
                GRANT EXECUTE ON FUNCTION public.{function_name}() TO daep_privileged_login;
            END IF;
        END
        $$;
    """)


def upgrade():
    if op.get_bind().dialect.name != "postgresql":
        return

    # Keep trigger lookups invoker-scoped: referenced rows remain subject to RLS.
    _install_guard(
        "daep_validate_artifact_version_scope",
        "daep_artifact_version_scope_guard",
        "artifact_versions",
        "artifact_id, task_id, work_package_id, tenant_id, actor_type, actor_member_id, agent_id, reviewed_by_member_id",
        """
        SELECT p.tenant_id INTO related_tenant_id
          FROM public.tasks t
          JOIN public.requirements r ON r.id = t.requirement_id
          JOIN public.projects p ON p.id = r.project_id
         WHERE t.id = NEW.task_id;
        IF NOT FOUND OR related_tenant_id <> NEW.tenant_id THEN
            RAISE EXCEPTION 'Artifact version task does not belong to tenant'
                USING ERRCODE = '23514';
        END IF;

        SELECT a.task_id, a.tenant_id
          INTO related_task_id, related_tenant_id
          FROM public.artifacts a
         WHERE a.id = NEW.artifact_id;
        IF NOT FOUND OR related_task_id <> NEW.task_id
           OR related_tenant_id <> NEW.tenant_id THEN
            RAISE EXCEPTION 'Artifact version artifact does not match task and tenant'
                USING ERRCODE = '23514';
        END IF;

        IF NEW.work_package_id IS NOT NULL THEN
            SELECT wp.tenant_id, wp.child_task_id, wp.project_id
              INTO related_tenant_id, related_task_id, related_project_id
              FROM public.task_work_packages wp
             WHERE wp.id = NEW.work_package_id;
            IF NOT FOUND OR related_tenant_id <> NEW.tenant_id
               OR related_task_id <> NEW.task_id
               OR related_project_id IS DISTINCT FROM (
                    SELECT r.project_id FROM public.tasks t
                    JOIN public.requirements r ON r.id = t.requirement_id
                    WHERE t.id = NEW.task_id
               ) THEN
                RAISE EXCEPTION 'Artifact version work package does not match task and tenant'
                    USING ERRCODE = '23514';
            END IF;
        END IF;

        IF NEW.actor_type = 'MEMBER' AND NEW.actor_member_id IS NOT NULL THEN
            SELECT m.tenant_id INTO related_tenant_id
              FROM public.members m WHERE m.id = NEW.actor_member_id;
            IF NOT FOUND OR related_tenant_id <> NEW.tenant_id THEN
                RAISE EXCEPTION 'Artifact version actor member does not belong to tenant'
                    USING ERRCODE = '23514';
            END IF;
        ELSIF NEW.actor_type = 'AGENT' THEN
            SELECT ag.tenant_id, ag.owner_member_id
              INTO related_tenant_id, related_owner_member_id
              FROM public.agents ag WHERE ag.id = NEW.agent_id;
            IF NOT FOUND OR related_tenant_id <> NEW.tenant_id THEN
                RAISE EXCEPTION 'Artifact version Agent does not belong to tenant'
                    USING ERRCODE = '23514';
            END IF;
            IF NEW.actor_member_id IS NOT NULL THEN
                RAISE EXCEPTION 'Agent artifact version cannot also have a member actor'
                    USING ERRCODE = '23514';
            END IF;
        END IF;

        IF NEW.reviewed_by_member_id IS NOT NULL THEN
            SELECT m.tenant_id INTO related_tenant_id
              FROM public.members m WHERE m.id = NEW.reviewed_by_member_id;
            IF NOT FOUND OR related_tenant_id <> NEW.tenant_id THEN
                RAISE EXCEPTION 'Artifact reviewer does not belong to tenant'
                    USING ERRCODE = '23514';
            END IF;
        END IF;
        """,
    )

    _install_guard(
        "daep_validate_project_risk_event_scope",
        "daep_project_risk_event_scope_guard",
        "project_risk_events",
        "tenant_id, project_id, task_id, artifact_version_id, source_member_id, source_agent_id, assignee_member_id",
        """
        SELECT p.tenant_id INTO related_tenant_id
          FROM public.projects p WHERE p.id = NEW.project_id;
        IF NOT FOUND OR related_tenant_id <> NEW.tenant_id THEN
            RAISE EXCEPTION 'Risk event project does not belong to tenant'
                USING ERRCODE = '23514';
        END IF;

        SELECT r.project_id INTO related_project_id
          FROM public.tasks t
          JOIN public.requirements r ON r.id = t.requirement_id
         WHERE t.id = NEW.task_id;
        IF NOT FOUND OR related_project_id <> NEW.project_id THEN
            RAISE EXCEPTION 'Risk event task does not belong to project'
                USING ERRCODE = '23514';
        END IF;

        SELECT av.tenant_id, av.task_id
          INTO related_tenant_id, related_task_id
          FROM public.artifact_versions av WHERE av.id = NEW.artifact_version_id;
        IF NOT FOUND OR related_tenant_id <> NEW.tenant_id
           OR related_task_id <> NEW.task_id THEN
            RAISE EXCEPTION 'Risk event artifact version does not match task and tenant'
                USING ERRCODE = '23514';
        END IF;

        IF NEW.source_member_id IS NOT NULL THEN
            SELECT m.tenant_id INTO related_tenant_id
              FROM public.members m WHERE m.id = NEW.source_member_id;
            IF NOT FOUND OR related_tenant_id <> NEW.tenant_id THEN
                RAISE EXCEPTION 'Risk event source member does not belong to tenant'
                    USING ERRCODE = '23514';
            END IF;
        END IF;
        IF NEW.assignee_member_id IS NOT NULL THEN
            SELECT m.tenant_id INTO related_tenant_id
              FROM public.members m WHERE m.id = NEW.assignee_member_id;
            IF NOT FOUND OR related_tenant_id <> NEW.tenant_id THEN
                RAISE EXCEPTION 'Risk event assignee does not belong to tenant'
                    USING ERRCODE = '23514';
            END IF;
        END IF;
        IF NEW.source_agent_id IS NOT NULL THEN
            SELECT ag.tenant_id INTO related_tenant_id
              FROM public.agents ag WHERE ag.id = NEW.source_agent_id;
            IF NOT FOUND OR related_tenant_id <> NEW.tenant_id THEN
                RAISE EXCEPTION 'Risk event source Agent does not belong to tenant'
                    USING ERRCODE = '23514';
            END IF;
        END IF;
        """,
    )

    _install_guard(
        "daep_validate_project_risk_occurrence_scope",
        "daep_project_risk_occurrence_scope_guard",
        "project_risk_occurrences",
        "tenant_id, project_id, task_id, risk_id, artifact_version_id, actor_member_id, agent_id",
        """
        SELECT p.tenant_id INTO related_tenant_id
          FROM public.projects p WHERE p.id = NEW.project_id;
        IF NOT FOUND OR related_tenant_id <> NEW.tenant_id THEN
            RAISE EXCEPTION 'Risk occurrence project does not belong to tenant'
                USING ERRCODE = '23514';
        END IF;

        SELECT r.project_id INTO related_project_id
          FROM public.tasks t
          JOIN public.requirements r ON r.id = t.requirement_id
         WHERE t.id = NEW.task_id;
        IF NOT FOUND OR related_project_id <> NEW.project_id THEN
            RAISE EXCEPTION 'Risk occurrence task does not belong to project'
                USING ERRCODE = '23514';
        END IF;

        SELECT re.tenant_id, re.project_id, re.task_id
          INTO related_tenant_id, related_project_id, related_task_id
          FROM public.project_risk_events re WHERE re.id = NEW.risk_id;
        IF NOT FOUND OR related_tenant_id <> NEW.tenant_id
           OR related_project_id <> NEW.project_id
           OR related_task_id <> NEW.task_id THEN
            RAISE EXCEPTION 'Risk occurrence parent risk does not match project, task and tenant'
                USING ERRCODE = '23514';
        END IF;

        SELECT av.tenant_id, av.task_id
          INTO related_tenant_id, related_task_id
          FROM public.artifact_versions av WHERE av.id = NEW.artifact_version_id;
        IF NOT FOUND OR related_tenant_id <> NEW.tenant_id
           OR related_task_id <> NEW.task_id THEN
            RAISE EXCEPTION 'Risk occurrence artifact version does not match task and tenant'
                USING ERRCODE = '23514';
        END IF;

        IF NEW.actor_member_id IS NOT NULL THEN
            SELECT m.tenant_id INTO related_tenant_id
              FROM public.members m WHERE m.id = NEW.actor_member_id;
            IF NOT FOUND OR related_tenant_id <> NEW.tenant_id THEN
                RAISE EXCEPTION 'Risk occurrence actor member does not belong to tenant'
                    USING ERRCODE = '23514';
            END IF;
        END IF;
        IF NEW.agent_id IS NOT NULL THEN
            SELECT ag.tenant_id INTO related_tenant_id
              FROM public.agents ag WHERE ag.id = NEW.agent_id;
            IF NOT FOUND OR related_tenant_id <> NEW.tenant_id THEN
                RAISE EXCEPTION 'Risk occurrence Agent does not belong to tenant'
                    USING ERRCODE = '23514';
            END IF;
        END IF;
        """,
    )


def downgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    for trigger, table in (
        ("daep_project_risk_occurrence_scope_guard", "project_risk_occurrences"),
        ("daep_project_risk_event_scope_guard", "project_risk_events"),
        ("daep_artifact_version_scope_guard", "artifact_versions"),
    ):
        op.execute(f"DROP TRIGGER IF EXISTS {trigger} ON public.{table}")
    for function in (
        "daep_validate_project_risk_occurrence_scope",
        "daep_validate_project_risk_event_scope",
        "daep_validate_artifact_version_scope",
    ):
        op.execute(f"DROP FUNCTION IF EXISTS public.{function}()")
