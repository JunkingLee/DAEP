-- SEC-03: PostgreSQL negative regressions for Collaboration Session Member ownership.
-- Runs after migrations as the CI database owner. Fixtures are rolled back.
BEGIN;

INSERT INTO public.tenants (id, name, status, created_at)
VALUES ('sec03-tenant-other', 'SEC03 Other Tenant', 'ACTIVE', now()::text)
ON CONFLICT (id) DO NOTHING;

INSERT INTO public.members (id, name, role, token, created_at, tenant_id)
VALUES (
  'sec03-member-other', 'SEC03 Other Tenant Member', 'developer',
  'sec03-token-other', now()::text, 'sec03-tenant-other'
)
ON CONFLICT (id) DO NOTHING;

INSERT INTO public.projects (id, name, description, created_by, created_at, tenant_id)
VALUES (
  'sec03-project', 'SEC03 Project', '', 'member-admin',
  now()::text, 'tenant-default'
);

INSERT INTO public.requirements (id, project_id, title, description, acceptance_criteria, status, created_at)
VALUES (
  'sec03-requirement', 'sec03-project', 'SEC03 Requirement', '', '[]',
  'OPEN', now()::text
);

INSERT INTO public.tasks (id, requirement_id, title, description, status, progress, created_at, updated_at)
VALUES
 ('sec03-task', 'sec03-requirement', 'SEC03 Task', '', 'READY', 0, now()::text, now()::text),
 ('sec03-task-responsible', 'sec03-requirement', 'SEC03 Responsible Negative', '', 'READY', 0, now()::text, now()::text),
 ('sec03-task-creator', 'sec03-requirement', 'SEC03 Creator Negative', '', 'READY', 0, now()::text, now()::text);

DO $sec03_session_member_negative$
DECLARE
  rejected boolean;
  actual_sqlstate text;
BEGIN
  -- Positive control: both creator and responsible Member belong to the tenant.
  INSERT INTO public.agent_collaboration_sessions (
    id, tenant_id, project_id, task_id, responsible_member_id,
    status, created_by_member_id, policy_version, created_at, updated_at
  ) VALUES (
    'sec03-session-valid', 'tenant-default', 'sec03-project', 'sec03-task',
    'member-admin', 'OPEN', 'member-admin', 1, now()::text, now()::text
  );

  -- INSERT: cross-tenant responsible Member must be rejected.
  rejected := false;
  actual_sqlstate := NULL;
  BEGIN
    INSERT INTO public.agent_collaboration_sessions (
      id, tenant_id, project_id, task_id, responsible_member_id,
      status, created_by_member_id, policy_version, created_at, updated_at
    ) VALUES (
      'sec03-session-bad-responsible', 'tenant-default', 'sec03-project',
      'sec03-task-responsible', 'sec03-member-other', 'OPEN',
      'member-admin', 1, now()::text, now()::text
    );
    RAISE EXCEPTION 'SEC-03 failed: cross-tenant responsible Member INSERT was accepted';
  EXCEPTION WHEN check_violation THEN
    GET STACKED DIAGNOSTICS actual_sqlstate = RETURNED_SQLSTATE;
    rejected := true;
  END;
  IF NOT rejected OR actual_sqlstate <> '23514' THEN
    RAISE EXCEPTION 'SEC-03 failed: responsible Member INSERT did not raise check_violation';
  END IF;

  -- INSERT: cross-tenant creator Member must be rejected.
  rejected := false;
  actual_sqlstate := NULL;
  BEGIN
    INSERT INTO public.agent_collaboration_sessions (
      id, tenant_id, project_id, task_id, responsible_member_id,
      status, created_by_member_id, policy_version, created_at, updated_at
    ) VALUES (
      'sec03-session-bad-creator', 'tenant-default', 'sec03-project',
      'sec03-task-creator', 'member-admin', 'OPEN',
      'sec03-member-other', 1, now()::text, now()::text
    );
    RAISE EXCEPTION 'SEC-03 failed: cross-tenant creator Member INSERT was accepted';
  EXCEPTION WHEN check_violation THEN
    GET STACKED DIAGNOSTICS actual_sqlstate = RETURNED_SQLSTATE;
    rejected := true;
  END;
  IF NOT rejected OR actual_sqlstate <> '23514' THEN
    RAISE EXCEPTION 'SEC-03 failed: creator Member INSERT did not raise check_violation';
  END IF;

  -- UPDATE: changing the responsible Member across tenants must be rejected.
  rejected := false;
  actual_sqlstate := NULL;
  BEGIN
    UPDATE public.agent_collaboration_sessions
       SET responsible_member_id = 'sec03-member-other'
     WHERE id = 'sec03-session-valid';
    RAISE EXCEPTION 'SEC-03 failed: cross-tenant responsible Member UPDATE was accepted';
  EXCEPTION WHEN check_violation THEN
    GET STACKED DIAGNOSTICS actual_sqlstate = RETURNED_SQLSTATE;
    rejected := true;
  END;
  IF NOT rejected OR actual_sqlstate <> '23514' THEN
    RAISE EXCEPTION 'SEC-03 failed: responsible Member UPDATE did not raise check_violation';
  END IF;

  -- UPDATE: changing the creator Member across tenants must be rejected.
  rejected := false;
  actual_sqlstate := NULL;
  BEGIN
    UPDATE public.agent_collaboration_sessions
       SET created_by_member_id = 'sec03-member-other'
     WHERE id = 'sec03-session-valid';
    RAISE EXCEPTION 'SEC-03 failed: cross-tenant creator Member UPDATE was accepted';
  EXCEPTION WHEN check_violation THEN
    GET STACKED DIAGNOSTICS actual_sqlstate = RETURNED_SQLSTATE;
    rejected := true;
  END;
  IF NOT rejected OR actual_sqlstate <> '23514' THEN
    RAISE EXCEPTION 'SEC-03 failed: creator Member UPDATE did not raise check_violation';
  END IF;

  -- Rejected writes must leave the original valid Session unchanged.
  IF NOT EXISTS (
    SELECT 1 FROM public.agent_collaboration_sessions
     WHERE id = 'sec03-session-valid'
       AND tenant_id = 'tenant-default'
       AND responsible_member_id = 'member-admin'
       AND created_by_member_id = 'member-admin'
       AND status = 'OPEN'
  ) THEN
    RAISE EXCEPTION 'SEC-03 failed: rejected write changed the valid Session';
  END IF;
END
$sec03_session_member_negative$;

ROLLBACK;
