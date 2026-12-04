-- SEC-04: PostgreSQL negative regressions for Collaboration Message / Proposal authorization.
-- Run after migrations as the database owner. Every fixture is rolled back.
BEGIN;

INSERT INTO public.tenants (id, name, status, created_at)
VALUES ('sec04-tenant-other', 'SEC04 Other Tenant', 'ACTIVE', now()::text)
ON CONFLICT (id) DO NOTHING;

INSERT INTO public.members (id, name, role, token, created_at, tenant_id)
VALUES
 ('sec04-member-owner', 'SEC04 Owner', 'developer', 'sec04-token-owner', now()::text, 'tenant-default'),
 ('sec04-member-other', 'SEC04 Other Tenant', 'developer', 'sec04-token-other', now()::text, 'sec04-tenant-other')
ON CONFLICT (id) DO NOTHING;

INSERT INTO public.projects (id, name, description, created_by, created_at, tenant_id)
VALUES
 ('sec04-project', 'SEC04 Project', '', 'member-admin', now()::text, 'tenant-default'),
 ('sec04-project-other', 'SEC04 Other Project', '', 'sec04-member-other', now()::text, 'sec04-tenant-other');

INSERT INTO public.requirements (id, project_id, title, description, acceptance_criteria, status, created_at)
VALUES
 ('sec04-req', 'sec04-project', 'SEC04 Requirement', '', '[]', 'OPEN', now()::text),
 ('sec04-req-other', 'sec04-project-other', 'SEC04 Other Requirement', '', '[]', 'OPEN', now()::text);

INSERT INTO public.tasks (id, requirement_id, title, description, status, progress, created_at, updated_at)
VALUES
 ('sec04-task-a', 'sec04-req', 'SEC04 Task A', '', 'READY', 0, now()::text, now()::text),
 ('sec04-task-b', 'sec04-req', 'SEC04 Task B', '', 'READY', 0, now()::text, now()::text),
 ('sec04-task-other', 'sec04-req-other', 'SEC04 Other Task', '', 'READY', 0, now()::text, now()::text);

INSERT INTO public.agents (id, owner_member_id, tenant_id, name, description, status, created_at, updated_at)
VALUES
 ('sec04-agent-a', 'sec04-member-owner', 'tenant-default', 'SEC04 Agent A', '', 'ACTIVE', now()::text, now()::text),
 ('sec04-agent-b', 'sec04-member-owner', 'tenant-default', 'SEC04 Agent B', '', 'ACTIVE', now()::text, now()::text),
 ('sec04-agent-other', 'sec04-member-other', 'sec04-tenant-other', 'SEC04 Other Agent', '', 'ACTIVE', now()::text, now()::text);

INSERT INTO public.agent_collaboration_sessions (
 id, tenant_id, project_id, task_id, responsible_member_id, status,
 created_by_member_id, policy_version, created_at, updated_at
)
VALUES
 ('sec04-session-a', 'tenant-default', 'sec04-project', 'sec04-task-a', 'sec04-member-owner', 'OPEN', 'sec04-member-owner', 1, now()::text, now()::text),
 ('sec04-session-b', 'tenant-default', 'sec04-project', 'sec04-task-b', 'sec04-member-owner', 'OPEN', 'sec04-member-owner', 1, now()::text, now()::text);

INSERT INTO public.agent_collaboration_grants (
 id, tenant_id, project_id, task_id, session_id, agent_id, owner_member_id,
 authorized_by_member_id, scopes_json, resource_scope_json, status,
 created_at, updated_at, expires_at
)
VALUES
 ('sec04-grant-a', 'tenant-default', 'sec04-project', 'sec04-task-a', 'sec04-session-a',
  'sec04-agent-a', 'sec04-member-owner', 'sec04-member-owner', '[]', '{}', 'AUTHORIZED',
  now()::text, now()::text, '9999-12-31T23:59:59+00:00'),
 ('sec04-grant-b', 'tenant-default', 'sec04-project', 'sec04-task-b', 'sec04-session-b',
  'sec04-agent-a', 'sec04-member-owner', 'sec04-member-owner', '[]', '{}', 'AUTHORIZED',
  now()::text, now()::text, '9999-12-31T23:59:59+00:00');

DO $sec04_message_proposal_negative$
DECLARE
  rejected boolean;
  actual_sqlstate text;
BEGIN
  -- Positive controls: authorized human and Agent messages, plus a valid proposal.
  INSERT INTO public.agent_collaboration_messages (
    id, tenant_id, project_id, task_id, session_id, author_type,
    author_member_id, message_type, content, metadata_json, created_at
  ) VALUES (
    'sec04-message-member-valid', 'tenant-default', 'sec04-project', 'sec04-task-a',
    'sec04-session-a', 'MEMBER', 'sec04-member-owner', 'MESSAGE', 'valid member message', '{}', now()::text
  );

  INSERT INTO public.agent_collaboration_messages (
    id, tenant_id, project_id, task_id, session_id, author_type,
    author_agent_id, agent_owner_member_id, collaboration_grant_id,
    message_type, content, metadata_json, created_at
  ) VALUES (
    'sec04-message-agent-valid', 'tenant-default', 'sec04-project', 'sec04-task-a',
    'sec04-session-a', 'AGENT', 'sec04-agent-a', 'sec04-member-owner', 'sec04-grant-a',
    'MESSAGE', 'valid agent message', '{}', now()::text
  );

  INSERT INTO public.agent_collaboration_proposals (
    id, tenant_id, project_id, task_id, session_id, proposal_type,
    proposed_by_agent_id, owner_member_id, collaboration_grant_id,
    payload_json, status, created_at
  ) VALUES (
    'sec04-proposal-valid', 'tenant-default', 'sec04-project', 'sec04-task-a',
    'sec04-session-a', 'HELP_REQUEST', 'sec04-agent-a', 'sec04-member-owner',
    'sec04-grant-a', '{}', 'PENDING', now()::text
  );

  -- A MEMBER author from another tenant must be rejected by the trigger.
  rejected := false; actual_sqlstate := NULL;
  BEGIN
    INSERT INTO public.agent_collaboration_messages (
      id, tenant_id, project_id, task_id, session_id, author_type,
      author_member_id, message_type, content, metadata_json, created_at
    ) VALUES (
      'sec04-message-cross-member', 'tenant-default', 'sec04-project', 'sec04-task-a',
      'sec04-session-a', 'MEMBER', 'sec04-member-other', 'MESSAGE', 'invalid', '{}', now()::text
    );
    RAISE EXCEPTION 'SEC-04 failed: cross-tenant message author was accepted';
  EXCEPTION WHEN check_violation THEN
    GET STACKED DIAGNOSTICS actual_sqlstate = RETURNED_SQLSTATE; rejected := true;
  END;
  IF NOT rejected OR actual_sqlstate <> '23514' THEN
    RAISE EXCEPTION 'SEC-04 failed: cross-tenant message author did not raise 23514';
  END IF;

  -- Agent message with a Grant from another Session must be rejected.
  rejected := false; actual_sqlstate := NULL;
  BEGIN
    INSERT INTO public.agent_collaboration_messages (
      id, tenant_id, project_id, task_id, session_id, author_type,
      author_agent_id, agent_owner_member_id, collaboration_grant_id,
      message_type, content, metadata_json, created_at
    ) VALUES (
      'sec04-message-wrong-grant', 'tenant-default', 'sec04-project', 'sec04-task-a',
      'sec04-session-a', 'AGENT', 'sec04-agent-a', 'sec04-member-owner', 'sec04-grant-b',
      'MESSAGE', 'invalid grant scope', '{}', now()::text
    );
    RAISE EXCEPTION 'SEC-04 failed: message with wrong-session Grant was accepted';
  EXCEPTION WHEN check_violation THEN
    GET STACKED DIAGNOSTICS actual_sqlstate = RETURNED_SQLSTATE; rejected := true;
  END;
  IF NOT rejected OR actual_sqlstate <> '23514' THEN
    RAISE EXCEPTION 'SEC-04 failed: wrong-session message Grant did not raise 23514';
  END IF;

  -- Agent identity and owner must match the selected Grant and tenant.
  rejected := false; actual_sqlstate := NULL;
  BEGIN
    INSERT INTO public.agent_collaboration_messages (
      id, tenant_id, project_id, task_id, session_id, author_type,
      author_agent_id, agent_owner_member_id, collaboration_grant_id,
      message_type, content, metadata_json, created_at
    ) VALUES (
      'sec04-message-wrong-agent', 'tenant-default', 'sec04-project', 'sec04-task-a',
      'sec04-session-a', 'AGENT', 'sec04-agent-b', 'sec04-member-owner', 'sec04-grant-a',
      'MESSAGE', 'invalid agent binding', '{}', now()::text
    );
    RAISE EXCEPTION 'SEC-04 failed: message with mismatched Agent was accepted';
  EXCEPTION WHEN check_violation THEN
    GET STACKED DIAGNOSTICS actual_sqlstate = RETURNED_SQLSTATE; rejected := true;
  END;
  IF NOT rejected OR actual_sqlstate <> '23514' THEN
    RAISE EXCEPTION 'SEC-04 failed: mismatched message Agent did not raise 23514';
  END IF;

  -- Proposal Grant must match proposer, owner, task and Session.
  rejected := false; actual_sqlstate := NULL;
  BEGIN
    INSERT INTO public.agent_collaboration_proposals (
      id, tenant_id, project_id, task_id, session_id, proposal_type,
      proposed_by_agent_id, owner_member_id, collaboration_grant_id,
      payload_json, status, created_at
    ) VALUES (
      'sec04-proposal-wrong-grant', 'tenant-default', 'sec04-project', 'sec04-task-a',
      'sec04-session-a', 'HELP_REQUEST', 'sec04-agent-a', 'sec04-member-owner',
      'sec04-grant-b', '{}', 'PENDING', now()::text
    );
    RAISE EXCEPTION 'SEC-04 failed: proposal with wrong-session Grant was accepted';
  EXCEPTION WHEN check_violation THEN
    GET STACKED DIAGNOSTICS actual_sqlstate = RETURNED_SQLSTATE; rejected := true;
  END;
  IF NOT rejected OR actual_sqlstate <> '23514' THEN
    RAISE EXCEPTION 'SEC-04 failed: wrong-session proposal Grant did not raise 23514';
  END IF;

  -- Proposal decider is tenant-scoped, including UPDATE authorization changes.
  rejected := false; actual_sqlstate := NULL;
  BEGIN
    UPDATE public.agent_collaboration_proposals
       SET decided_by_member_id = 'sec04-member-other', status = 'REJECTED', decided_at = now()::text
     WHERE id = 'sec04-proposal-valid';
    RAISE EXCEPTION 'SEC-04 failed: cross-tenant proposal decider UPDATE was accepted';
  EXCEPTION WHEN check_violation THEN
    GET STACKED DIAGNOSTICS actual_sqlstate = RETURNED_SQLSTATE; rejected := true;
  END;
  IF NOT rejected OR actual_sqlstate <> '23514' THEN
    RAISE EXCEPTION 'SEC-04 failed: cross-tenant proposal decider did not raise 23514';
  END IF;

  -- UPDATE cannot rebind a valid Agent message to a different Session Grant.
  rejected := false; actual_sqlstate := NULL;
  BEGIN
    UPDATE public.agent_collaboration_messages
       SET collaboration_grant_id = 'sec04-grant-b'
     WHERE id = 'sec04-message-agent-valid';
    RAISE EXCEPTION 'SEC-04 failed: cross-session message Grant UPDATE was accepted';
  EXCEPTION WHEN check_violation THEN
    GET STACKED DIAGNOSTICS actual_sqlstate = RETURNED_SQLSTATE; rejected := true;
  END;
  IF NOT rejected OR actual_sqlstate <> '23514' THEN
    RAISE EXCEPTION 'SEC-04 failed: cross-session message Grant UPDATE did not raise 23514';
  END IF;

  -- Failed writes must not alter any valid source row.
  IF NOT EXISTS (
    SELECT 1 FROM public.agent_collaboration_messages
     WHERE id = 'sec04-message-agent-valid'
       AND session_id = 'sec04-session-a'
       AND author_agent_id = 'sec04-agent-a'
       AND collaboration_grant_id = 'sec04-grant-a'
  ) THEN
    RAISE EXCEPTION 'SEC-04 failed: rejected write changed valid Agent message';
  END IF;
  IF NOT EXISTS (
    SELECT 1 FROM public.agent_collaboration_proposals
     WHERE id = 'sec04-proposal-valid'
       AND session_id = 'sec04-session-a'
       AND collaboration_grant_id = 'sec04-grant-a'
       AND decided_by_member_id IS NULL
       AND status = 'PENDING'
  ) THEN
    RAISE EXCEPTION 'SEC-04 failed: rejected write changed valid Proposal';
  END IF;
END
$sec04_message_proposal_negative$;

ROLLBACK;
