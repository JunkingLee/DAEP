"""RC60: enforce tenant and resource scope for Agent grants and collaboration."""

from alembic import op

revision = "0050_rc60_agent_collaboration_scope"
down_revision = "0049_rc59_quality_artifact_scope"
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
            scope_session_id text;
            scope_agent_owner_id text;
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


_TASK_SCOPE = """
    SELECT p.tenant_id, p.id
      INTO scope_tenant_id, scope_project_id
      FROM public.tasks t
      JOIN public.requirements r ON r.id = t.requirement_id
      JOIN public.projects p ON p.id = r.project_id
     WHERE t.id = NEW.task_id;
    IF NOT FOUND OR scope_tenant_id <> NEW.tenant_id
       OR scope_project_id <> NEW.project_id THEN
        RAISE EXCEPTION 'Agent resource task, project and tenant scope mismatch'
            USING ERRCODE = '23514';
    END IF;
"""


def upgrade():
    if op.get_bind().dialect.name != "postgresql":
        return

    # Task Execution Grants: the recorded Agent owner must really own the
    # Agent, while the human assignee and authorizer must belong to the tenant.
    _guard(
        "daep_validate_agent_task_grant_scope",
        "daep_agent_task_grant_scope_guard",
        "agent_task_grants",
        "tenant_id, project_id, task_id, agent_id, owner_member_id, human_assignee_member_id, authorized_by_member_id",
        _TASK_SCOPE + """
        SELECT ag.tenant_id, ag.owner_member_id
          INTO scope_tenant_id, scope_agent_owner_id
          FROM public.agents ag WHERE ag.id = NEW.agent_id;
        IF NOT FOUND OR scope_tenant_id <> NEW.tenant_id
           OR scope_agent_owner_id <> NEW.owner_member_id THEN
            RAISE EXCEPTION 'Task grant Agent owner or tenant mismatch'
                USING ERRCODE = '23514';
        END IF;
        FOREACH scope_member_tenant_id IN ARRAY ARRAY[NEW.owner_member_id, NEW.human_assignee_member_id, NEW.authorized_by_member_id]
        LOOP
            IF NOT EXISTS (
                SELECT 1 FROM public.members m
                 WHERE m.id = scope_member_tenant_id AND m.tenant_id = NEW.tenant_id
            ) THEN
                RAISE EXCEPTION 'Task grant member does not belong to tenant'
                    USING ERRCODE = '23514';
            END IF;
        END LOOP;
        IF NEW.revoked_by_member_id IS NOT NULL AND NOT EXISTS (
            SELECT 1 FROM public.members m
             WHERE m.id = NEW.revoked_by_member_id AND m.tenant_id = NEW.tenant_id
        ) THEN
            RAISE EXCEPTION 'Task grant revoker does not belong to tenant'
                USING ERRCODE = '23514';
        END IF;
        """,
    )

    _guard(
        "daep_validate_agent_task_policy_scope",
        "daep_agent_task_policy_scope_guard",
        "agent_task_execution_policies",
        "tenant_id, project_id, task_id, responsible_member_id",
        _TASK_SCOPE + """
        IF NOT EXISTS (
            SELECT 1 FROM public.members m
             WHERE m.id = NEW.responsible_member_id AND m.tenant_id = NEW.tenant_id
        ) THEN
            RAISE EXCEPTION 'Task policy responsible Member does not belong to tenant'
                USING ERRCODE = '23514';
        END IF;
        """,
    )

    _guard(
        "daep_validate_agent_task_contribution_scope",
        "daep_agent_task_contribution_scope_guard",
        "agent_task_contributions",
        "tenant_id, project_id, task_id, grant_id, agent_id",
        _TASK_SCOPE + """
        IF NOT EXISTS (
            SELECT 1 FROM public.agent_task_grants g
             WHERE g.id = NEW.grant_id
               AND g.tenant_id = NEW.tenant_id
               AND g.project_id = NEW.project_id
               AND g.task_id = NEW.task_id
               AND g.agent_id = NEW.agent_id
        ) THEN
            RAISE EXCEPTION 'Task contribution Grant does not match task, project, Agent and tenant'
                USING ERRCODE = '23514';
        END IF;
        """,
    )

    _guard(
        "daep_validate_agent_collaboration_session_scope",
        "daep_agent_collaboration_session_scope_guard",
        "agent_collaboration_sessions",
        "tenant_id, project_id, task_id, responsible_member_id, created_by_member_id",
        _TASK_SCOPE + """
        FOREACH scope_member_tenant_id IN ARRAY ARRAY[NEW.responsible_member_id, NEW.created_by_member_id]
        LOOP
            IF NOT EXISTS (
                SELECT 1 FROM public.members m
                 WHERE m.id = scope_member_tenant_id AND m.tenant_id = NEW.tenant_id
            ) THEN
                RAISE EXCEPTION 'Collaboration session Member does not belong to tenant'
                    USING ERRCODE = '23514';
            END IF;
        END LOOP;
        """,
    )

    _guard(
        "daep_validate_agent_collaboration_grant_scope",
        "daep_agent_collaboration_grant_scope_guard",
        "agent_collaboration_grants",
        "tenant_id, project_id, task_id, session_id, agent_id, owner_member_id, authorized_by_member_id, revoked_by_member_id",
        _TASK_SCOPE + """
        SELECT s.tenant_id, s.project_id, s.task_id
          INTO scope_tenant_id, scope_project_id, scope_task_id
          FROM public.agent_collaboration_sessions s WHERE s.id = NEW.session_id;
        IF NOT FOUND OR scope_tenant_id <> NEW.tenant_id
           OR scope_project_id <> NEW.project_id OR scope_task_id <> NEW.task_id THEN
            RAISE EXCEPTION 'Collaboration Grant Session does not match project, task and tenant'
                USING ERRCODE = '23514';
        END IF;

        SELECT ag.tenant_id, ag.owner_member_id
          INTO scope_tenant_id, scope_agent_owner_id
          FROM public.agents ag WHERE ag.id = NEW.agent_id;
        IF NOT FOUND OR scope_tenant_id <> NEW.tenant_id
           OR scope_agent_owner_id <> NEW.owner_member_id THEN
            RAISE EXCEPTION 'Collaboration Grant Agent owner or tenant mismatch'
                USING ERRCODE = '23514';
        END IF;

        FOREACH scope_member_tenant_id IN ARRAY ARRAY[NEW.owner_member_id, NEW.authorized_by_member_id]
        LOOP
            IF NOT EXISTS (
                SELECT 1 FROM public.members m
                 WHERE m.id = scope_member_tenant_id AND m.tenant_id = NEW.tenant_id
            ) THEN
                RAISE EXCEPTION 'Collaboration Grant Member does not belong to tenant'
                    USING ERRCODE = '23514';
            END IF;
        END LOOP;
        IF NEW.revoked_by_member_id IS NOT NULL AND NOT EXISTS (
            SELECT 1 FROM public.members m
             WHERE m.id = NEW.revoked_by_member_id AND m.tenant_id = NEW.tenant_id
        ) THEN
            RAISE EXCEPTION 'Collaboration Grant revoker does not belong to tenant'
                USING ERRCODE = '23514';
        END IF;
        """,
    )

    _guard(
        "daep_validate_agent_collaboration_message_scope",
        "daep_agent_collaboration_message_scope_guard",
        "agent_collaboration_messages",
        "tenant_id, project_id, task_id, session_id, author_type, author_member_id, author_agent_id, agent_owner_member_id, collaboration_grant_id",
        _TASK_SCOPE + """
        SELECT s.tenant_id, s.project_id, s.task_id
          INTO scope_tenant_id, scope_project_id, scope_task_id
          FROM public.agent_collaboration_sessions s WHERE s.id = NEW.session_id;
        IF NOT FOUND OR scope_tenant_id <> NEW.tenant_id
           OR scope_project_id <> NEW.project_id OR scope_task_id <> NEW.task_id THEN
            RAISE EXCEPTION 'Collaboration Message Session does not match project, task and tenant'
                USING ERRCODE = '23514';
        END IF;

        IF NEW.author_type = 'MEMBER' THEN
            IF NOT EXISTS (
                SELECT 1 FROM public.members m
                 WHERE m.id = NEW.author_member_id AND m.tenant_id = NEW.tenant_id
            ) THEN
                RAISE EXCEPTION 'Collaboration Message author does not belong to tenant'
                    USING ERRCODE = '23514';
            END IF;
        ELSE
            SELECT ag.tenant_id, ag.owner_member_id
              INTO scope_tenant_id, scope_agent_owner_id
              FROM public.agents ag WHERE ag.id = NEW.author_agent_id;
            IF NOT FOUND OR scope_tenant_id <> NEW.tenant_id
               OR scope_agent_owner_id <> NEW.agent_owner_member_id THEN
                RAISE EXCEPTION 'Collaboration Message Agent owner or tenant mismatch'
                    USING ERRCODE = '23514';
            END IF;
            IF NOT EXISTS (
                SELECT 1 FROM public.agent_collaboration_grants g
                 WHERE g.id = NEW.collaboration_grant_id
                   AND g.tenant_id = NEW.tenant_id
                   AND g.project_id = NEW.project_id
                   AND g.task_id = NEW.task_id
                   AND g.session_id = NEW.session_id
                   AND g.agent_id = NEW.author_agent_id
                   AND g.owner_member_id = NEW.agent_owner_member_id
            ) THEN
                RAISE EXCEPTION 'Collaboration Message Grant does not match author and session scope'
                    USING ERRCODE = '23514';
            END IF;
        END IF;
        """,
    )

    _guard(
        "daep_validate_agent_collaboration_proposal_scope",
        "daep_agent_collaboration_proposal_scope_guard",
        "agent_collaboration_proposals",
        "tenant_id, project_id, task_id, session_id, proposed_by_agent_id, owner_member_id, collaboration_grant_id, decided_by_member_id",
        _TASK_SCOPE + """
        SELECT s.tenant_id, s.project_id, s.task_id
          INTO scope_tenant_id, scope_project_id, scope_task_id
          FROM public.agent_collaboration_sessions s WHERE s.id = NEW.session_id;
        IF NOT FOUND OR scope_tenant_id <> NEW.tenant_id
           OR scope_project_id <> NEW.project_id OR scope_task_id <> NEW.task_id THEN
            RAISE EXCEPTION 'Collaboration Proposal Session does not match project, task and tenant'
                USING ERRCODE = '23514';
        END IF;

        SELECT ag.tenant_id, ag.owner_member_id
          INTO scope_tenant_id, scope_agent_owner_id
          FROM public.agents ag WHERE ag.id = NEW.proposed_by_agent_id;
        IF NOT FOUND OR scope_tenant_id <> NEW.tenant_id
           OR scope_agent_owner_id <> NEW.owner_member_id THEN
            RAISE EXCEPTION 'Collaboration Proposal Agent owner or tenant mismatch'
                USING ERRCODE = '23514';
        END IF;

        IF NOT EXISTS (
            SELECT 1 FROM public.agent_collaboration_grants g
             WHERE g.id = NEW.collaboration_grant_id
               AND g.tenant_id = NEW.tenant_id
               AND g.project_id = NEW.project_id
               AND g.task_id = NEW.task_id
               AND g.session_id = NEW.session_id
               AND g.agent_id = NEW.proposed_by_agent_id
               AND g.owner_member_id = NEW.owner_member_id
        ) THEN
            RAISE EXCEPTION 'Collaboration Proposal Grant does not match proposer and session scope'
                USING ERRCODE = '23514';
        END IF;

        IF NEW.decided_by_member_id IS NOT NULL AND NOT EXISTS (
            SELECT 1 FROM public.members m
             WHERE m.id = NEW.decided_by_member_id AND m.tenant_id = NEW.tenant_id
        ) THEN
            RAISE EXCEPTION 'Collaboration Proposal decider does not belong to tenant'
                USING ERRCODE = '23514';
        END IF;
        """,
    )


def downgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    guards = (
        ("daep_agent_collaboration_proposal_scope_guard", "agent_collaboration_proposals", "daep_validate_agent_collaboration_proposal_scope"),
        ("daep_agent_collaboration_message_scope_guard", "agent_collaboration_messages", "daep_validate_agent_collaboration_message_scope"),
        ("daep_agent_collaboration_grant_scope_guard", "agent_collaboration_grants", "daep_validate_agent_collaboration_grant_scope"),
        ("daep_agent_collaboration_session_scope_guard", "agent_collaboration_sessions", "daep_validate_agent_collaboration_session_scope"),
        ("daep_agent_task_contribution_scope_guard", "agent_task_contributions", "daep_validate_agent_task_contribution_scope"),
        ("daep_agent_task_policy_scope_guard", "agent_task_execution_policies", "daep_validate_agent_task_policy_scope"),
        ("daep_agent_task_grant_scope_guard", "agent_task_grants", "daep_validate_agent_task_grant_scope"),
    )
    for trigger, table, _function in guards:
        op.execute(f"DROP TRIGGER IF EXISTS {trigger} ON public.{table}")
    for _trigger, _table, function in guards:
        op.execute(f"DROP FUNCTION IF EXISTS public.{function}()")
