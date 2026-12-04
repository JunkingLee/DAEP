-- SEC-01: PostgreSQL negative regression for Execution Policy tenant ownership.
-- Runs as the migration CI database owner after all migrations. All fixtures are
-- rolled back so this test is repeatable and cannot pollute the CI database.
BEGIN;

INSERT INTO public.tenants (id, name, status, created_at)
VALUES ('sec01-tenant-other', 'SEC01 Other Tenant', 'ACTIVE', now()::text)
ON CONFLICT (id) DO NOTHING;

INSERT INTO public.members (id, name, role, token, created_at, tenant_id)
VALUES (
    'sec01-member-other', 'SEC01 Other Tenant Member', 'developer',
    'sec01-token-never-used', now()::text, 'sec01-tenant-other'
)
ON CONFLICT (id) DO NOTHING;

INSERT INTO public.projects (id, name, description, created_by, created_at, tenant_id)
VALUES (
    'sec01-project', 'SEC01 Project', '', 'member-admin',
    now()::text, 'tenant-default'
);

INSERT INTO public.requirements (
    id, project_id, title, description, acceptance_criteria, status, created_at
)
VALUES (
    'sec01-requirement', 'sec01-project', 'SEC01 Requirement', '', '[]',
    'OPEN', now()::text
);

INSERT INTO public.tasks (
    id, requirement_id, title, description, status, progress, created_at, updated_at
)
VALUES (
    'sec01-task', 'sec01-requirement', 'SEC01 Task', '', 'READY', 0,
    now()::text, now()::text
);

DO $sec01_execution_policy_negative$
DECLARE
    rejected boolean := false;
    actual_sqlstate text;
BEGIN
    -- Control case: a responsible Member in the same tenant is accepted.
    INSERT INTO public.agent_task_execution_policies (
        id, tenant_id, project_id, task_id, responsible_member_id,
        allow_multiple_agents, max_agents, collaboration_mode,
        policy_version, created_at, updated_at
    )
    VALUES (
        'sec01-policy', 'tenant-default', 'sec01-project', 'sec01-task',
        'member-admin', false, 1, 'TEAM', 1, now()::text, now()::text
    );

    -- Negative case 1: INSERT with a cross-tenant responsible Member.
    BEGIN
        INSERT INTO public.agent_task_execution_policies (
            id, tenant_id, project_id, task_id, responsible_member_id,
            allow_multiple_agents, max_agents, collaboration_mode,
            policy_version, created_at, updated_at
        )
        VALUES (
            'sec01-policy-cross-tenant-insert', 'tenant-default',
            'sec01-project', 'sec01-task', 'sec01-member-other',
            false, 1, 'TEAM', 1, now()::text, now()::text
        );
        RAISE EXCEPTION 'SEC-01 failed: cross-tenant responsible Member INSERT was accepted';
    EXCEPTION WHEN check_violation THEN
        GET STACKED DIAGNOSTICS actual_sqlstate = RETURNED_SQLSTATE;
        rejected := true;
    END;
    IF NOT rejected OR actual_sqlstate <> '23514' THEN
        RAISE EXCEPTION 'SEC-01 failed: INSERT rejection was not the expected check_violation';
    END IF;

    -- Negative case 2: UPDATE must be guarded as well as INSERT.
    rejected := false;
    actual_sqlstate := NULL;
    BEGIN
        UPDATE public.agent_task_execution_policies
           SET responsible_member_id = 'sec01-member-other'
         WHERE id = 'sec01-policy';
        RAISE EXCEPTION 'SEC-01 failed: cross-tenant responsible Member UPDATE was accepted';
    EXCEPTION WHEN check_violation THEN
        GET STACKED DIAGNOSTICS actual_sqlstate = RETURNED_SQLSTATE;
        rejected := true;
    END;
    IF NOT rejected OR actual_sqlstate <> '23514' THEN
        RAISE EXCEPTION 'SEC-01 failed: UPDATE rejection was not the expected check_violation';
    END IF;

    -- Failed writes must not alter the previously valid policy.
    IF NOT EXISTS (
        SELECT 1 FROM public.agent_task_execution_policies
         WHERE id = 'sec01-policy'
           AND responsible_member_id = 'member-admin'
           AND tenant_id = 'tenant-default'
    ) THEN
        RAISE EXCEPTION 'SEC-01 failed: rejected write changed the valid policy';
    END IF;
END
$sec01_execution_policy_negative$;

ROLLBACK;
