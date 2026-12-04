"""RC61: enforce Agent identity, binding and assignment resource scope."""

from alembic import op

revision = "0051_rc61_agent_identity_scope"
down_revision = "0050_rc60_agent_collaboration_scope"
branch_labels = None
depends_on = None


def _guard(function_name, trigger_name, table_name, columns, body):
    op.execute(f"""
        CREATE OR REPLACE FUNCTION public.{function_name}()
        RETURNS trigger
        LANGUAGE plpgsql
        SET search_path = pg_catalog, public
        AS $$
        DECLARE
            scope_tenant_id text;
            scope_project_id text;
            scope_task_id text;
            scope_agent_tenant_id text;
            scope_member_tenant_id text;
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

    _guard(
        "daep_validate_agent_identity_scope",
        "daep_agent_identity_scope_guard",
        "agents",
        "tenant_id, owner_member_id",
        """
        IF NOT EXISTS (
            SELECT 1 FROM public.members m
             WHERE m.id = NEW.owner_member_id AND m.tenant_id = NEW.tenant_id
        ) THEN
            RAISE EXCEPTION 'Agent owner does not belong to Agent tenant'
                USING ERRCODE = '23514';
        END IF;
        """,
    )

    _guard(
        "daep_validate_agent_token_scope",
        "daep_agent_token_scope_guard",
        "agent_tokens",
        "tenant_id, agent_id",
        """
        SELECT ag.tenant_id INTO scope_agent_tenant_id
          FROM public.agents ag WHERE ag.id = NEW.agent_id;
        IF NOT FOUND OR scope_agent_tenant_id <> NEW.tenant_id THEN
            RAISE EXCEPTION 'Agent token does not match Agent tenant'
                USING ERRCODE = '23514';
        END IF;
        """,
    )

    _guard(
        "daep_validate_agent_project_binding_scope",
        "daep_agent_project_binding_scope_guard",
        "agent_project_bindings",
        "tenant_id, project_id, agent_id",
        """
        SELECT p.tenant_id INTO scope_tenant_id
          FROM public.projects p WHERE p.id = NEW.project_id;
        IF NOT FOUND OR scope_tenant_id <> NEW.tenant_id THEN
            RAISE EXCEPTION 'Agent project binding project does not belong to tenant'
                USING ERRCODE = '23514';
        END IF;
        SELECT ag.tenant_id INTO scope_agent_tenant_id
          FROM public.agents ag WHERE ag.id = NEW.agent_id;
        IF NOT FOUND OR scope_agent_tenant_id <> NEW.tenant_id THEN
            RAISE EXCEPTION 'Agent project binding Agent does not belong to tenant'
                USING ERRCODE = '23514';
        END IF;
        """,
    )

    _guard(
        "daep_validate_agent_task_assignment_scope",
        "daep_agent_task_assignment_scope_guard",
        "agent_task_assignments",
        "tenant_id, project_id, task_id, agent_id, assigned_by_member_id",
        """
        SELECT p.tenant_id, p.id
          INTO scope_tenant_id, scope_project_id
          FROM public.tasks t
          JOIN public.requirements r ON r.id = t.requirement_id
          JOIN public.projects p ON p.id = r.project_id
         WHERE t.id = NEW.task_id;
        IF NOT FOUND OR scope_tenant_id <> NEW.tenant_id
           OR scope_project_id <> NEW.project_id THEN
            RAISE EXCEPTION 'Agent assignment task, project and tenant scope mismatch'
                USING ERRCODE = '23514';
        END IF;

        SELECT ag.tenant_id INTO scope_agent_tenant_id
          FROM public.agents ag WHERE ag.id = NEW.agent_id;
        IF NOT FOUND OR scope_agent_tenant_id <> NEW.tenant_id THEN
            RAISE EXCEPTION 'Agent assignment Agent does not belong to tenant'
                USING ERRCODE = '23514';
        END IF;

        IF NOT EXISTS (
            SELECT 1 FROM public.members m
             WHERE m.id = NEW.assigned_by_member_id AND m.tenant_id = NEW.tenant_id
        ) THEN
            RAISE EXCEPTION 'Agent assignment actor does not belong to tenant'
                USING ERRCODE = '23514';
        END IF;

        IF NOT EXISTS (
            SELECT 1 FROM public.agent_project_bindings b
             WHERE b.project_id = NEW.project_id
               AND b.agent_id = NEW.agent_id
               AND b.tenant_id = NEW.tenant_id
               AND b.status = 'ACTIVE'
        ) THEN
            RAISE EXCEPTION 'Agent assignment requires an active project binding'
                USING ERRCODE = '23514';
        END IF;
        """,
    )


def downgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    guards = (
        ("daep_agent_task_assignment_scope_guard", "agent_task_assignments", "daep_validate_agent_task_assignment_scope"),
        ("daep_agent_project_binding_scope_guard", "agent_project_bindings", "daep_validate_agent_project_binding_scope"),
        ("daep_agent_token_scope_guard", "agent_tokens", "daep_validate_agent_token_scope"),
        ("daep_agent_identity_scope_guard", "agents", "daep_validate_agent_identity_scope"),
    )
    for trigger, table, _function in guards:
        op.execute(f"DROP TRIGGER IF EXISTS {trigger} ON public.{table}")
    for _trigger, _table, function in guards:
        op.execute(f"DROP FUNCTION IF EXISTS public.{function}()")
