-- SEC-02: PostgreSQL negative regressions for Task Contribution / Grant linkage.
-- Run after migrations as the CI database owner. Fixtures are rolled back.
BEGIN;

INSERT INTO public.tenants (id, name, status, created_at)
VALUES ('sec02-tenant-other', 'SEC02 Other Tenant', 'ACTIVE', now()::text)
ON CONFLICT (id) DO NOTHING;

INSERT INTO public.members (id, name, role, token, created_at, tenant_id)
VALUES
 ('sec02-member-default', 'SEC02 Default Owner', 'developer', 'sec02-token-default', now()::text, 'tenant-default'),
 ('sec02-member-other', 'SEC02 Other Owner', 'developer', 'sec02-token-other', now()::text, 'sec02-tenant-other')
ON CONFLICT (id) DO NOTHING;

INSERT INTO public.projects (id, name, description, created_by, created_at, tenant_id)
VALUES
 ('sec02-project-default', 'SEC02 Default Project', '', 'member-admin', now()::text, 'tenant-default'),
 ('sec02-project-other', 'SEC02 Other Project', '', 'sec02-member-other', now()::text, 'sec02-tenant-other');

INSERT INTO public.requirements (id, project_id, title, description, acceptance_criteria, status, created_at)
VALUES
 ('sec02-req-default', 'sec02-project-default', 'SEC02 Default Requirement', '', '[]', 'OPEN', now()::text),
 ('sec02-req-other', 'sec02-project-other', 'SEC02 Other Requirement', '', '[]', 'OPEN', now()::text);

INSERT INTO public.tasks (id, requirement_id, title, description, status, progress, created_at, updated_at)
VALUES
 ('sec02-task-default', 'sec02-req-default', 'SEC02 Default Task', '', 'READY', 0, now()::text, now()::text),
 ('sec02-task-default-2', 'sec02-req-default', 'SEC02 Second Task', '', 'READY', 0, now()::text, now()::text),
 ('sec02-task-other', 'sec02-req-other', 'SEC02 Other Task', '', 'READY', 0, now()::text, now()::text);

INSERT INTO public.agents (id, owner_member_id, tenant_id, name, description, status, created_at, updated_at)
VALUES
 ('sec02-agent-default', 'member-admin', 'tenant-default', 'SEC02 Default Agent', '', 'ACTIVE', now()::text, now()::text),
 ('sec02-agent-other', 'member-admin', 'tenant-default', 'SEC02 Second Agent', '', 'ACTIVE', now()::text, now()::text),
 ('sec02-agent-cross-tenant', 'sec02-member-other', 'sec02-tenant-other', 'SEC02 Other Tenant Agent', '', 'ACTIVE', now()::text, now()::text);

INSERT INTO public.agent_task_grants (
 id, tenant_id, project_id, task_id, agent_id, owner_member_id,
 human_assignee_member_id, authorized_by_member_id, scope_json, status,
 created_at, updated_at, expires_at
)
VALUES
 ('sec02-grant-default', 'tenant-default', 'sec02-project-default', 'sec02-task-default',
  'sec02-agent-default', 'member-admin', 'member-admin', 'member-admin', '[]',
  'AUTHORIZED', now()::text, now()::text, '9999-12-31T23:59:59+00:00'),
 ('sec02-grant-other', 'sec02-tenant-other', 'sec02-project-other', 'sec02-task-other',
  'sec02-agent-cross-tenant', 'sec02-member-other', 'sec02-member-other', 'sec02-member-other', '[]',
  'AUTHORIZED', now()::text, now()::text, '9999-12-31T23:59:59+00:00');

DO $sec02_contribution_negative$
DECLARE
  rejected boolean;
  actual_sqlstate text;
BEGIN
  -- Positive control: the matching Grant / Task / Agent / Tenant is accepted.
  INSERT INTO public.agent_task_contributions (
    id, tenant_id, project_id, task_id, grant_id, agent_id,
    contribution_type, progress, summary, payload_json, created_at
  )
  VALUES (
    'sec02-contribution-valid', 'tenant-default', 'sec02-project-default',
    'sec02-task-default', 'sec02-grant-default', 'sec02-agent-default',
    'PROGRESS', 25, 'valid control', '{}', now()::text
  );

  -- Missing Grant.
  rejected := false;
  actual_sqlstate := NULL;
  BEGIN
    INSERT INTO public.agent_task_contributions (
      id, tenant_id, project_id, task_id, grant_id, agent_id,
      contribution_type, progress, summary, payload_json, created_at
    ) VALUES (
      'sec02-contribution-no-grant', 'tenant-default', 'sec02-project-default',
      'sec02-task-default', 'sec02-grant-missing', 'sec02-agent-default',
      'PROGRESS', 30, 'missing grant', '{}', now()::text
    );
    RAISE EXCEPTION 'SEC-02 failed: contribution with missing Grant was accepted';
  EXCEPTION WHEN check_violation THEN
    GET STACKED DIAGNOSTICS actual_sqlstate = RETURNED_SQLSTATE;
    rejected := true;
  END;
  IF NOT rejected OR actual_sqlstate <> '23514' THEN
    RAISE EXCEPTION 'SEC-02 failed: missing Grant did not raise expected check_violation';
  END IF;

  -- Grant exists, but belongs to another Agent.
  rejected := false;
  actual_sqlstate := NULL;
  BEGIN
    INSERT INTO public.agent_task_contributions (
      id, tenant_id, project_id, task_id, grant_id, agent_id,
      contribution_type, progress, summary, payload_json, created_at
    ) VALUES (
      'sec02-contribution-agent-mismatch', 'tenant-default', 'sec02-project-default',
      'sec02-task-default', 'sec02-grant-default', 'sec02-agent-other',
      'PROGRESS', 35, 'agent mismatch', '{}', now()::text
    );
    RAISE EXCEPTION 'SEC-02 failed: contribution with mismatched Agent was accepted';
  EXCEPTION WHEN check_violation THEN
    GET STACKED DIAGNOSTICS actual_sqlstate = RETURNED_SQLSTATE;
    rejected := true;
  END;
  IF NOT rejected OR actual_sqlstate <> '23514' THEN
    RAISE EXCEPTION 'SEC-02 failed: Agent mismatch did not raise expected check_violation';
  END IF;

  -- Grant exists, but is scoped to another Task.
  rejected := false;
  actual_sqlstate := NULL;
  BEGIN
    INSERT INTO public.agent_task_contributions (
      id, tenant_id, project_id, task_id, grant_id, agent_id,
      contribution_type, progress, summary, payload_json, created_at
    ) VALUES (
      'sec02-contribution-task-mismatch', 'tenant-default', 'sec02-project-default',
      'sec02-task-default-2', 'sec02-grant-default', 'sec02-agent-default',
      'PROGRESS', 40, 'task mismatch', '{}', now()::text
    );
    RAISE EXCEPTION 'SEC-02 failed: contribution with mismatched Task was accepted';
  EXCEPTION WHEN check_violation THEN
    GET STACKED DIAGNOSTICS actual_sqlstate = RETURNED_SQLSTATE;
    rejected := true;
  END;
  IF NOT rejected OR actual_sqlstate <> '23514' THEN
    RAISE EXCEPTION 'SEC-02 failed: Task mismatch did not raise expected check_violation';
  END IF;

  -- Grant exists, but belongs to another Tenant / Project / Task.
  rejected := false;
  actual_sqlstate := NULL;
  BEGIN
    INSERT INTO public.agent_task_contributions (
      id, tenant_id, project_id, task_id, grant_id, agent_id,
      contribution_type, progress, summary, payload_json, created_at
    ) VALUES (
      'sec02-contribution-tenant-mismatch', 'tenant-default', 'sec02-project-default',
      'sec02-task-default', 'sec02-grant-other', 'sec02-agent-cross-tenant',
      'PROGRESS', 45, 'tenant mismatch', '{}', now()::text
    );
    RAISE EXCEPTION 'SEC-02 failed: contribution referencing cross-tenant Grant was accepted';
  EXCEPTION WHEN check_violation THEN
    GET STACKED DIAGNOSTICS actual_sqlstate = RETURNED_SQLSTATE;
    rejected := true;
  END;
  IF NOT rejected OR actual_sqlstate <> '23514' THEN
    RAISE EXCEPTION 'SEC-02 failed: Tenant mismatch did not raise expected check_violation';
  END IF;

  -- UPDATE must be guarded too, and rejected updates must preserve the valid row.
  rejected := false;
  actual_sqlstate := NULL;
  BEGIN
    UPDATE public.agent_task_contributions
       SET grant_id = 'sec02-grant-other'
     WHERE id = 'sec02-contribution-valid';
    RAISE EXCEPTION 'SEC-02 failed: cross-tenant Grant UPDATE was accepted';
  EXCEPTION WHEN check_violation THEN
    GET STACKED DIAGNOSTICS actual_sqlstate = RETURNED_SQLSTATE;
    rejected := true;
  END;
  IF NOT rejected OR actual_sqlstate <> '23514' THEN
    RAISE EXCEPTION 'SEC-02 failed: UPDATE did not raise expected check_violation';
  END IF;

  IF NOT EXISTS (
    SELECT 1 FROM public.agent_task_contributions
     WHERE id = 'sec02-contribution-valid'
       AND tenant_id = 'tenant-default'
       AND project_id = 'sec02-project-default'
       AND task_id = 'sec02-task-default'
       AND grant_id = 'sec02-grant-default'
       AND agent_id = 'sec02-agent-default'
  ) THEN
    RAISE EXCEPTION 'SEC-02 failed: rejected write changed the valid Contribution';
  END IF;
END
$sec02_contribution_negative$;

ROLLBACK;
