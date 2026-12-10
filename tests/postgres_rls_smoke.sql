-- Exercise RLS as a non-owner, non-superuser role. Run after Alembic migrations.
DO $rls_shape_check$
DECLARE
  table_name text;
  expected_tables text[] := ARRAY[
    'members','projects','events','artifacts','outbox','messages',
    'project_agents','task_delegations','task_work_packages',
    'project_approvals','requirements','tasks','project_members',
    'assignments','dependencies','agents','agent_tokens',
    'agent_project_bindings','agent_task_assignments','artifact_versions',
    'agent_task_grants','agent_task_execution_policies',
    'agent_task_contributions','agent_collaboration_sessions',
    'agent_collaboration_grants','agent_collaboration_messages',
    'agent_collaboration_proposals','project_workflows','project_gates',
    'project_risk_events','project_risk_occurrences','member_notification_preferences',
    'task_regressions'
  ];
BEGIN
  FOREACH table_name IN ARRAY expected_tables LOOP
    IF NOT EXISTS (
      SELECT 1
      FROM pg_class c
      JOIN pg_namespace n ON n.oid = c.relnamespace
      WHERE n.nspname = 'public'
        AND c.relname = table_name
        AND c.relkind = 'r'
        AND c.relrowsecurity
        AND c.relforcerowsecurity
    ) THEN
      RAISE EXCEPTION 'RLS policy shape failed: public.% must have ENABLE and FORCE ROW LEVEL SECURITY', table_name;
    END IF;
  END LOOP;
END
$rls_shape_check$;

-- Inventory audit: future public business tables must not silently ship without
-- both ENABLE and FORCE RLS. alembic_version is migration metadata, not tenant data.
DO $rls_inventory_audit$
DECLARE
  unprotected_table text;
  unsafe_policy text;
  unrestricted_write_policy text;
  overlapping_permissive_policy text;
BEGIN
  SELECT format('%I.%I', n.nspname, c.relname)
    INTO unprotected_table
  FROM pg_class c
  JOIN pg_namespace n ON n.oid = c.relnamespace
  WHERE n.nspname = 'public'
    AND c.relkind IN ('r', 'p')
    AND c.relname <> 'alembic_version'
    AND (NOT c.relrowsecurity OR NOT c.relforcerowsecurity)
  ORDER BY c.relname
  LIMIT 1;

  IF unprotected_table IS NOT NULL THEN
    RAISE EXCEPTION 'RLS inventory audit failed: % must have ENABLE and FORCE ROW LEVEL SECURITY', unprotected_table;
  END IF;

  -- Custom GUCs are caller-settable. They must never be used as an
  -- authorization bypass in policy predicates or WITH CHECK expressions.
  SELECT format('%I.%I policy %I', n.nspname, c.relname, pol.polname)
    INTO unsafe_policy
  FROM pg_policy pol
  JOIN pg_class c ON c.oid = pol.polrelid
  JOIN pg_namespace n ON n.oid = c.relnamespace
  WHERE n.nspname = 'public'
    AND (
      lower(COALESCE(pg_get_expr(pol.polqual, pol.polrelid), '')) LIKE '%app.platform_admin%'
      OR lower(COALESCE(pg_get_expr(pol.polwithcheck, pol.polrelid), '')) LIKE '%app.platform_admin%'
      OR lower(COALESCE(pg_get_expr(pol.polqual, pol.polrelid), '')) LIKE '%app.internal_service%'
      OR lower(COALESCE(pg_get_expr(pol.polwithcheck, pol.polrelid), '')) LIKE '%app.internal_service%'
      OR lower(COALESCE(pg_get_expr(pol.polqual, pol.polrelid), '')) LIKE '%app.auth_lookup%'
      OR lower(COALESCE(pg_get_expr(pol.polwithcheck, pol.polrelid), '')) LIKE '%app.auth_lookup%'
    )
  ORDER BY c.relname, pol.polname
  LIMIT 1;

  IF unsafe_policy IS NOT NULL THEN
    RAISE EXCEPTION 'RLS policy uses a caller-controlled privileged GUC: %', unsafe_policy;
  END IF;

  -- PostgreSQL combines permissive policies with OR. For write policies,
  -- require an explicit row predicate for UPDATE and an explicit new-row
  -- predicate for INSERT. For ALL/UPDATE, PostgreSQL may safely reuse USING
  -- as the implicit WITH CHECK expression when WITH CHECK is omitted.
  SELECT format('%I.%I policy %I (command %s)', n.nspname, c.relname, pol.polname, pol.polcmd)
    INTO unrestricted_write_policy
  FROM pg_policy pol
  JOIN pg_class c ON c.oid = pol.polrelid
  JOIN pg_namespace n ON n.oid = c.relnamespace
  WHERE n.nspname = 'public'
    AND (
      (pol.polcmd IN ('w', '*') AND pol.polqual IS NULL)
      OR
      (pol.polcmd IN ('a', '*') AND pol.polwithcheck IS NULL AND pol.polqual IS NULL)
    )
  ORDER BY c.relname, pol.polname
  LIMIT 1;

  IF unrestricted_write_policy IS NOT NULL THEN
    RAISE EXCEPTION 'RLS write policy lacks an effective USING/WITH CHECK restriction: %', unrestricted_write_policy;
  END IF;

  -- Permissive policies are OR-combined. The current DAEP schema uses one
  -- tenant boundary policy per table; overlapping permissive policies would
  -- silently widen access unless explicitly reviewed and tested.
  SELECT format('%I.%I policies %I + %I', n.nspname, c.relname, p1.polname, p2.polname)
    INTO overlapping_permissive_policy
  FROM pg_policy p1
  JOIN pg_policy p2
    ON p1.polrelid = p2.polrelid
   AND p1.oid < p2.oid
   AND p1.polpermissive
   AND p2.polpermissive
   AND (
     p1.polcmd = '*'
     OR p2.polcmd = '*'
     OR p1.polcmd = p2.polcmd
   )
  JOIN pg_class c ON c.oid = p1.polrelid
  JOIN pg_namespace n ON n.oid = c.relnamespace
  WHERE n.nspname = 'public'
  ORDER BY c.relname, p1.polname, p2.polname
  LIMIT 1;

  IF overlapping_permissive_policy IS NOT NULL THEN
    RAISE EXCEPTION 'Overlapping permissive RLS policies require explicit review: %', overlapping_permissive_policy;
  END IF;
END
$rls_inventory_audit$;

-- OIDC state is intentionally global (created before a tenant identity exists),
-- but only the application database roles may read or consume it.
DO $oidc_states_audit$
BEGIN
    IF NOT EXISTS (
        SELECT 1
        FROM pg_class c
        JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE n.nspname = 'public'
          AND c.relname = 'oidc_states'
          AND c.relrowsecurity
          AND c.relforcerowsecurity
    ) THEN
        RAISE EXCEPTION 'OIDC state storage must have ENABLE and FORCE RLS';
    END IF;

    IF NOT EXISTS (
        SELECT 1
        FROM pg_policies
        WHERE schemaname = 'public'
          AND tablename = 'oidc_states'
          AND policyname = 'daep_oidc_states_runtime'
          AND cmd = 'ALL'
          AND roles @> ARRAY['daep_runtime'::name, 'daep_privileged_login'::name]
          AND COALESCE(qual, '') = 'true'
          AND COALESCE(with_check, '') = 'true'
    ) THEN
        RAISE EXCEPTION 'OIDC state storage must use the explicit application-role policy';
    END IF;
END
$oidc_states_audit$;

-- schema_meta is bootstrap-only global metadata and is restricted to the
-- privileged internal-service connection.
DO $schema_meta_audit$
BEGIN
    IF NOT EXISTS (
        SELECT 1
        FROM pg_class c
        JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE n.nspname = 'public'
          AND c.relname = 'schema_meta'
          AND c.relrowsecurity
          AND c.relforcerowsecurity
    ) THEN
        RAISE EXCEPTION 'schema_meta must have ENABLE and FORCE RLS';
    END IF;

    IF NOT EXISTS (
        SELECT 1
        FROM pg_policies
        WHERE schemaname = 'public'
          AND tablename = 'schema_meta'
          AND policyname = 'daep_schema_meta_privileged'
          AND cmd = 'ALL'
          AND roles @> ARRAY['daep_privileged_login'::name]
          AND COALESCE(qual, '') = 'true'
          AND COALESCE(with_check, '') = 'true'
    ) THEN
        RAISE EXCEPTION 'schema_meta must be restricted to the privileged service role';
    END IF;
END
$schema_meta_audit$;

DO $schema_migrations_audit$
BEGIN
    IF NOT EXISTS (
        SELECT 1
        FROM pg_class c
        JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE n.nspname = 'public'
          AND c.relname = 'schema_migrations'
          AND c.relrowsecurity
          AND c.relforcerowsecurity
    ) THEN
        RAISE EXCEPTION 'schema_migrations must have ENABLE and FORCE RLS';
    END IF;

    IF NOT EXISTS (
        SELECT 1
        FROM pg_policies
        WHERE schemaname = 'public'
          AND tablename = 'schema_migrations'
          AND policyname = 'daep_schema_migrations_privileged'
          AND cmd = 'ALL'
          AND roles @> ARRAY['daep_privileged_login'::name]
          AND COALESCE(qual, '') = 'true'
          AND COALESCE(with_check, '') = 'true'
    ) THEN
        RAISE EXCEPTION 'schema_migrations must be restricted to the privileged service role';
    END IF;
END
$schema_migrations_audit$;

-- tenants is a global directory: runtime may read active rows, while writes
-- and inactive-row visibility are reserved for the privileged service role.
DO $tenants_directory_audit$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_class c
        JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE n.nspname = 'public' AND c.relname = 'tenants'
          AND c.relrowsecurity AND c.relforcerowsecurity
    ) THEN
        RAISE EXCEPTION 'tenants must have ENABLE and FORCE RLS';
    END IF;

    IF NOT EXISTS (
        SELECT 1 FROM pg_policies
        WHERE schemaname = 'public' AND tablename = 'tenants'
          AND policyname = 'daep_tenants_select' AND cmd = 'SELECT'
          AND roles @> ARRAY['daep_runtime'::name, 'daep_privileged_login'::name]
          AND position('current_user' in lower(qual)) > 0
          AND position('active' in lower(qual)) > 0
    ) THEN
        RAISE EXCEPTION 'tenants read policy must expose active rows to runtime and all rows to privileged service';
    END IF;

    IF (
        SELECT count(*) FROM pg_policies
        WHERE schemaname = 'public' AND tablename = 'tenants'
          AND policyname IN ('daep_tenants_insert','daep_tenants_update','daep_tenants_delete')
          AND 'daep_privileged_login' = ANY(roles::text[])
    ) <> 3 THEN
        RAISE EXCEPTION 'tenants write policies must be restricted to privileged service';
    END IF;

    IF EXISTS (
        SELECT 1 FROM pg_policies
        WHERE schemaname = 'public' AND tablename = 'tenants'
          AND cmd IN ('INSERT','UPDATE','DELETE')
          AND 'daep_runtime' = ANY(roles::text[])
    ) THEN
        RAISE EXCEPTION 'runtime role must not write the global tenants directory';
    END IF;
END
$tenants_directory_audit$;





DO $role_attribute_check$
DECLARE
  role_record record;
BEGIN
  IF (SELECT count(*) FROM pg_roles
      WHERE rolname IN ('daep_runtime','daep_privileged_login','daep_privileged','daep_authenticator')) <> 4 THEN
    RAISE EXCEPTION 'All four dedicated DAEP PostgreSQL roles must exist';
  END IF;

  FOR role_record IN
    SELECT rolname, rolcanlogin, rolinherit, rolsuper, rolcreatedb, rolcreaterole,
           rolreplication, rolbypassrls
    FROM pg_roles
    WHERE rolname IN ('daep_runtime','daep_privileged_login','daep_privileged','daep_authenticator')
  LOOP
    IF role_record.rolinherit THEN
      RAISE EXCEPTION 'Dedicated role % must be NOINHERIT; privilege use must remain explicit', role_record.rolname;
    END IF;
    IF role_record.rolname = 'daep_authenticator' THEN
      IF role_record.rolcanlogin OR NOT role_record.rolbypassrls OR role_record.rolsuper
         OR role_record.rolcreatedb OR role_record.rolcreaterole OR role_record.rolreplication THEN
        RAISE EXCEPTION 'Authenticator role must be NOLOGIN, NOSUPERUSER, non-privileged, BYPASSRLS';
      END IF;
    ELSE
      IF role_record.rolcanlogin AND role_record.rolbypassrls THEN
        RAISE EXCEPTION 'Login role % must never have BYPASSRLS', role_record.rolname;
      END IF;
      IF role_record.rolsuper OR role_record.rolcreatedb OR role_record.rolcreaterole OR role_record.rolreplication OR role_record.rolbypassrls THEN
        RAISE EXCEPTION 'Application role % has excessive PostgreSQL attributes', role_record.rolname;
      END IF;
    END IF;
  END LOOP;
  IF NOT pg_has_role('daep_privileged_login', 'daep_privileged', 'member') THEN
    RAISE EXCEPTION 'Privileged login must be a member of daep_privileged';
  END IF;
END
$role_attribute_check$;

DO $auth_function_acl_check$
BEGIN
  IF EXISTS (SELECT 1 FROM pg_proc WHERE proname='daep_authenticate_member')
     AND EXISTS (SELECT 1 FROM pg_proc p CROSS JOIN LATERAL aclexplode(COALESCE(p.proacl, acldefault('f', p.proowner))) acl WHERE p.oid = 'public.daep_authenticate_member(text,text)'::regprocedure AND acl.grantee = 0 AND acl.privilege_type = 'EXECUTE') THEN
    RAISE EXCEPTION 'PUBLIC must not execute daep_authenticate_member';
  END IF;
  IF EXISTS (SELECT 1 FROM pg_proc WHERE proname='daep_authenticate_agent_token')
     AND EXISTS (SELECT 1 FROM pg_proc p CROSS JOIN LATERAL aclexplode(COALESCE(p.proacl, acldefault('f', p.proowner))) acl WHERE p.oid = 'public.daep_authenticate_agent_token(text,text)'::regprocedure AND acl.grantee = 0 AND acl.privilege_type = 'EXECUTE') THEN
    RAISE EXCEPTION 'PUBLIC must not execute daep_authenticate_agent_token';
  END IF;
  IF NOT has_function_privilege('daep_runtime', 'public.daep_authenticate_member(text,text)', 'EXECUTE') THEN
    RAISE EXCEPTION 'Runtime role cannot execute member authentication helper';
  END IF;
  IF NOT has_function_privilege('daep_runtime', 'public.daep_authenticate_agent_token(text,text)', 'EXECUTE') THEN
    RAISE EXCEPTION 'Runtime role cannot execute Agent authentication helper';
  END IF;
  IF NOT has_function_privilege('daep_privileged_login', 'public.daep_authenticate_member(text,text)', 'EXECUTE')
     OR NOT has_function_privilege('daep_privileged_login', 'public.daep_authenticate_agent_token(text,text)', 'EXECUTE') THEN
    RAISE EXCEPTION 'Privileged login role cannot execute authentication helpers';
  END IF;
  IF position('password_status' IN pg_get_functiondef('public.daep_authenticate_member(text,text)'::regprocedure)) = 0 THEN
    RAISE EXCEPTION 'Member authentication helper does not enforce password_status';
  END IF;
END
$auth_function_acl_check$;

DO $lifecycle_definer_audit$
DECLARE
  lifecycle_owner oid;
BEGIN
  SELECT oid INTO lifecycle_owner
  FROM pg_roles
  WHERE rolname = 'daep_lifecycle_guard';

  IF lifecycle_owner IS NULL THEN
    RAISE EXCEPTION 'Dedicated daep_lifecycle_guard role is missing';
  END IF;

  IF EXISTS (
    SELECT 1 FROM pg_roles
    WHERE oid = lifecycle_owner
      AND (rolcanlogin OR rolinherit OR rolsuper OR rolcreatedb
           OR rolcreaterole OR rolreplication OR NOT rolbypassrls)
  ) THEN
    RAISE EXCEPTION 'Lifecycle guard must be NOLOGIN, NOINHERIT, non-privileged and BYPASSRLS';
  END IF;

  IF EXISTS (SELECT 1 FROM pg_auth_members WHERE roleid = lifecycle_owner OR member = lifecycle_owner) THEN
    RAISE EXCEPTION 'daep_lifecycle_guard must have no role memberships in either direction';
  END IF;

  IF EXISTS (
       SELECT 1
       FROM pg_namespace n
       CROSS JOIN LATERAL aclexplode(COALESCE(n.nspacl, acldefault('n', n.nspowner))) acl
       WHERE n.nspname = 'public'
         AND acl.grantee = 0
         AND acl.privilege_type = 'CREATE'
     )
     OR has_schema_privilege('daep_runtime', 'public', 'CREATE')
     OR has_schema_privilege('daep_privileged_login', 'public', 'CREATE')
     OR has_schema_privilege('daep_lifecycle_guard', 'public', 'CREATE') THEN
    RAISE EXCEPTION 'Untrusted application roles must not create objects in the SECURITY DEFINER search_path';
  END IF;

  IF NOT has_table_privilege('daep_lifecycle_guard', 'public.project_members', 'SELECT')
     OR has_table_privilege('daep_lifecycle_guard', 'public.projects', 'SELECT')
     OR has_table_privilege('daep_lifecycle_guard', 'public.members', 'SELECT')
     OR has_table_privilege('daep_lifecycle_guard', 'public.agents', 'SELECT')
     OR has_table_privilege('daep_lifecycle_guard', 'public.agent_tokens', 'SELECT') THEN
    RAISE EXCEPTION 'Lifecycle guard table privileges exceed project_members SELECT';
  END IF;

  IF EXISTS (
    SELECT 1
    FROM pg_proc p
    WHERE p.oid IN (
      to_regprocedure('public.daep_project_owner(text)'),
      to_regprocedure('public.daep_project_manager_or_owner(text)'),
      to_regprocedure('public.daep_enforce_project_lifecycle_owner()')
    )
      AND (
        NOT p.prosecdef
        OR NOT EXISTS (SELECT 1 FROM unnest(COALESCE(p.proconfig, ARRAY[]::text[])) cfg WHERE cfg = 'search_path=pg_catalog, public')
        OR NOT EXISTS (SELECT 1 FROM unnest(COALESCE(p.proconfig, ARRAY[]::text[])) cfg WHERE cfg = 'row_security=off')
      )
  ) THEN
    RAISE EXCEPTION 'Lifecycle definer functions must be SECURITY DEFINER with fixed search_path and row_security=off';
  END IF;

  IF EXISTS (
    SELECT 1
    FROM pg_proc p
    WHERE p.oid IN (
      to_regprocedure('public.daep_project_owner(text)'),
      to_regprocedure('public.daep_project_manager_or_owner(text)'),
      to_regprocedure('public.daep_enforce_project_lifecycle_owner()')
    )
    AND p.proowner <> lifecycle_owner
  ) THEN
    RAISE EXCEPTION 'Lifecycle SECURITY DEFINER function has an unexpected owner';
  END IF;

  IF EXISTS (
    SELECT 1
    FROM pg_proc p
    CROSS JOIN LATERAL aclexplode(COALESCE(p.proacl, acldefault('f', p.proowner))) acl
    WHERE p.oid IN (
      to_regprocedure('public.daep_project_owner(text)'),
      to_regprocedure('public.daep_project_manager_or_owner(text)'),
      to_regprocedure('public.daep_enforce_project_lifecycle_owner()')
    )
      AND acl.grantee = 0
      AND acl.privilege_type = 'EXECUTE'
  ) THEN
    RAISE EXCEPTION 'PUBLIC must not execute lifecycle SECURITY DEFINER functions';
  END IF;

  IF NOT has_function_privilege('daep_runtime', 'public.daep_project_owner(text)', 'EXECUTE')
     OR NOT has_function_privilege('daep_privileged_login', 'public.daep_project_owner(text)', 'EXECUTE') THEN
    RAISE EXCEPTION 'Application roles cannot execute the project-owner RLS predicate';
  END IF;
END
$lifecycle_definer_audit$;

DO $role_membership_audit$
DECLARE
  unexpected_login text;
BEGIN
  SELECT member_role.rolname INTO unexpected_login
  FROM pg_roles AS member_role
  WHERE member_role.rolcanlogin
    AND NOT member_role.rolsuper
    AND member_role.rolname <> 'daep_privileged_login'
    AND pg_has_role(member_role.rolname, 'daep_privileged', 'member')
  LIMIT 1;
  IF unexpected_login IS NOT NULL THEN
    RAISE EXCEPTION 'Unexpected login role % inherits daep_privileged membership', unexpected_login;
  END IF;

  IF EXISTS (
    SELECT 1 FROM pg_auth_members
    WHERE roleid = (SELECT oid FROM pg_roles WHERE rolname='daep_authenticator')
  ) THEN
    RAISE EXCEPTION 'No role may inherit daep_authenticator';
  END IF;
END
$role_membership_audit$;

DO $security_definer_audit$
DECLARE
  unsafe_function text;
BEGIN
  SELECT format('%I.%I(%s)', n.nspname, p.proname, pg_get_function_identity_arguments(p.oid))
    INTO unsafe_function
  FROM pg_proc p
  JOIN pg_namespace n ON n.oid=p.pronamespace
  WHERE p.prosecdef
    AND n.nspname NOT IN ('pg_catalog','information_schema')
    AND (
      NOT EXISTS (SELECT 1 FROM unnest(COALESCE(p.proconfig, ARRAY[]::text[])) cfg WHERE cfg LIKE 'search_path=%')
      OR NOT EXISTS (SELECT 1 FROM unnest(COALESCE(p.proconfig, ARRAY[]::text[])) cfg WHERE cfg = 'row_security=off')
      OR EXISTS (
        SELECT 1
        FROM aclexplode(COALESCE(p.proacl, acldefault('f', p.proowner))) acl
        WHERE acl.grantee = 0 AND acl.privilege_type = 'EXECUTE'
      )
    )
  LIMIT 1;
  IF unsafe_function IS NOT NULL THEN
    RAISE EXCEPTION 'SECURITY DEFINER function % has unsafe search_path, row_security, or PUBLIC EXECUTE ACL', unsafe_function;
  END IF;

  IF EXISTS (
    SELECT 1 FROM pg_proc p
    WHERE p.oid IN (
      to_regprocedure('public.daep_authenticate_member(text,text)'),
      to_regprocedure('public.daep_authenticate_agent_token(text,text)')
    )
    AND p.proowner <> (SELECT oid FROM pg_roles WHERE rolname='daep_authenticator')
  ) THEN
    RAISE EXCEPTION 'Authentication SECURITY DEFINER helper has unexpected owner';
  END IF;
END
$security_definer_audit$;

DO $grant_priv_check$
BEGIN
  IF has_table_privilege('daep_authenticator', 'agent_task_grants', 'SELECT') THEN
    RAISE EXCEPTION 'Agent authenticator role must not read task grants';
  END IF;
END
$grant_priv_check$;

DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'daep_rls_probe') THEN
    CREATE ROLE daep_rls_probe NOLOGIN NOBYPASSRLS;
  END IF;
END
$$;

GRANT USAGE ON SCHEMA public TO daep_rls_probe;
-- The probe role exercises the same narrow credential lookup path as runtime.
GRANT EXECUTE ON FUNCTION public.daep_authenticate_agent_token(text,text) TO daep_rls_probe;
GRANT EXECUTE ON FUNCTION public.daep_project_owner(text) TO daep_rls_probe;
GRANT SELECT, INSERT, UPDATE, DELETE ON projects, members, events, artifacts, outbox, messages, project_agents, task_delegations, task_work_packages, project_approvals, requirements, tasks, project_members, assignments, dependencies, agents, agent_tokens, agent_project_bindings, agent_task_assignments, artifact_versions, agent_task_grants, agent_task_execution_policies, agent_task_contributions, agent_collaboration_sessions, agent_collaboration_grants, agent_collaboration_messages, agent_collaboration_proposals, project_workflows, project_gates, project_risk_events, project_risk_occurrences, member_notification_preferences, task_regressions TO daep_rls_probe;

INSERT INTO projects (id, name, description, created_by, created_at, tenant_id)
VALUES
  ('rls-probe-a', 'RLS tenant A', '', NULL, now()::text, 'tenant-a'),
  ('rls-probe-b', 'RLS tenant B', '', NULL, now()::text, 'tenant-b')
ON CONFLICT (id) DO UPDATE SET tenant_id = EXCLUDED.tenant_id;

INSERT INTO members (id,name,role,token,created_at,tenant_id)
VALUES
  ('rls-member-a','RLS A','developer','rls-token-a','2026-11-18T00:00:00+00:00','tenant-a'),
  ('rls-member-b','RLS B','developer','rls-token-b','2026-11-18T00:00:00+00:00','tenant-b'),
  ('rls-member-a2','RLS A2','developer','rls-token-a2','2026-11-18T00:00:00+00:00','tenant-a'),
  ('rls-member-am','RLS AM','developer','rls-token-am','2026-11-18T00:00:00+00:00','tenant-a')
ON CONFLICT (id) DO NOTHING;

INSERT INTO requirements (id,project_id,title,description,acceptance_criteria,status,created_at)
VALUES
  ('rls-req-a','rls-probe-a','A requirement','','[]','OPEN','2026-11-18T00:00:00+00:00'),
  ('rls-req-b','rls-probe-b','B requirement','','[]','OPEN','2026-11-18T00:00:00+00:00')
ON CONFLICT (id) DO NOTHING;

INSERT INTO tasks (id,requirement_id,title,description,status,progress,created_at,updated_at)
VALUES
  ('rls-task-a','rls-req-a','A task','','READY',0,'2026-11-18T00:00:00+00:00','2026-11-18T00:00:00+00:00'),
  ('rls-task-b','rls-req-b','B task','','READY',0,'2026-11-18T00:00:00+00:00','2026-11-18T00:00:00+00:00')
ON CONFLICT (id) DO NOTHING;

INSERT INTO agents(id,owner_member_id,tenant_id,name,description,status,created_at,updated_at)
VALUES ('rls-agent-identity-a','rls-member-a','tenant-a','identity-a','','ACTIVE',now()::text,now()::text),
       ('rls-agent-identity-b','rls-member-b','tenant-b','identity-b','','ACTIVE',now()::text,now()::text)
ON CONFLICT (id) DO NOTHING;
INSERT INTO agent_tokens(id,agent_id,tenant_id,token_hash,status,created_at)
VALUES ('rls-agent-token-a','rls-agent-identity-a','tenant-a','hash-a','ACTIVE',now()::text),
       ('rls-agent-token-b','rls-agent-identity-b','tenant-b','hash-b','ACTIVE',now()::text)
ON CONFLICT (id) DO NOTHING;
INSERT INTO agent_project_bindings(project_id,agent_id,tenant_id,role,work_function,status,created_at,updated_at)
VALUES ('rls-probe-a','rls-agent-identity-a','tenant-a','member','developer','ACTIVE',now()::text,now()::text),
       ('rls-probe-b','rls-agent-identity-b','tenant-b','member','developer','ACTIVE',now()::text,now()::text)
ON CONFLICT (project_id,agent_id) DO NOTHING;
INSERT INTO agent_task_assignments(id,task_id,project_id,agent_id,tenant_id,assigned_by_member_id,status,created_at,updated_at)
VALUES ('rls-agent-assignment-a','rls-task-a','rls-probe-a','rls-agent-identity-a','tenant-a','rls-member-a','ASSIGNED',now()::text,now()::text),
       ('rls-agent-assignment-b','rls-task-b','rls-probe-b','rls-agent-identity-b','tenant-b','rls-member-b','ASSIGNED',now()::text,now()::text)
ON CONFLICT (id) DO NOTHING;

INSERT INTO project_members (project_id,member_id,role,joined_at)
VALUES ('rls-probe-a','rls-member-a','owner','2026-11-18T00:00:00+00:00'),
       ('rls-probe-b','rls-member-b','owner','2026-11-18T00:00:00+00:00'),
       ('rls-probe-a','rls-member-a2','member','2026-11-18T00:00:00+00:00'),
       ('rls-probe-a','rls-member-am','manager','2026-11-18T00:00:00+00:00')
ON CONFLICT DO NOTHING;
INSERT INTO assignments (task_id,member_id)
VALUES ('rls-task-a','rls-member-a'),('rls-task-b','rls-member-b')
ON CONFLICT DO NOTHING;


INSERT INTO agent_task_grants(
 id,tenant_id,project_id,task_id,agent_id,owner_member_id,human_assignee_member_id,
 authorized_by_member_id,scope_json,status,created_at,updated_at,expires_at
) VALUES
 ('rls-agent-grant-a','tenant-a','rls-probe-a','rls-task-a','rls-agent-identity-a','rls-member-a','rls-member-a','rls-member-a','["task.read"]','AUTHORIZED',now()::text,now()::text,(now()+interval '30 days')::text),
 ('rls-agent-grant-b','tenant-b','rls-probe-b','rls-task-b','rls-agent-identity-b','rls-member-b','rls-member-b','rls-member-b','["task.read"]','AUTHORIZED',now()::text,now()::text,(now()+interval '30 days')::text)
ON CONFLICT (id) DO NOTHING;

INSERT INTO agent_task_execution_policies(
 id,tenant_id,project_id,task_id,responsible_member_id,allow_multiple_agents,max_agents,
 collaboration_mode,policy_version,created_at,updated_at
) VALUES
 ('rls-policy-a','tenant-a','rls-probe-a','rls-task-a','rls-member-a',true,NULL,'TEAM',1,now()::text,now()::text),
 ('rls-policy-b','tenant-b','rls-probe-b','rls-task-b','rls-member-b',true,NULL,'TEAM',1,now()::text,now()::text)
ON CONFLICT (id) DO NOTHING;
INSERT INTO agent_collaboration_sessions(
 id,tenant_id,project_id,task_id,responsible_member_id,status,created_by_member_id,
 policy_version,created_at,updated_at
) VALUES
 ('rls-session-a','tenant-a','rls-probe-a','rls-task-a','rls-member-a','OPEN','rls-member-a',1,now()::text,now()::text),
 ('rls-session-b','tenant-b','rls-probe-b','rls-task-b','rls-member-b','OPEN','rls-member-b',1,now()::text,now()::text)
ON CONFLICT (id) DO NOTHING;
INSERT INTO agent_collaboration_grants(
 id,tenant_id,project_id,task_id,session_id,agent_id,owner_member_id,authorized_by_member_id,
 scopes_json,resource_scope_json,status,created_at,updated_at,expires_at,accepted_at
) VALUES
 ('rls-collab-grant-a','tenant-a','rls-probe-a','rls-task-a','rls-session-a','rls-agent-identity-a','rls-member-a','rls-member-a','["collaboration.message.read","collaboration.message.send"]','{}','ACCEPTED',now()::text,now()::text,(now()+interval '30 days')::text,now()::text),
 ('rls-collab-grant-b','tenant-b','rls-probe-b','rls-task-b','rls-session-b','rls-agent-identity-b','rls-member-b','rls-member-b','["collaboration.message.read","collaboration.message.send"]','{}','ACCEPTED',now()::text,now()::text,(now()+interval '30 days')::text,now()::text)
ON CONFLICT (id) DO NOTHING;
INSERT INTO agent_task_contributions(
 id,tenant_id,project_id,task_id,grant_id,agent_id,contribution_type,progress,summary,payload_json,created_at
) VALUES
 ('rls-contribution-a','tenant-a','rls-probe-a','rls-task-a','rls-agent-grant-a','rls-agent-identity-a','PROGRESS',25,'A contribution','{}',now()::text),
 ('rls-contribution-b','tenant-b','rls-probe-b','rls-task-b','rls-agent-grant-b','rls-agent-identity-b','PROGRESS',25,'B contribution','{}',now()::text)
ON CONFLICT (id) DO NOTHING;
INSERT INTO agent_collaboration_messages(
 id,tenant_id,project_id,task_id,session_id,author_type,author_agent_id,agent_owner_member_id,
 collaboration_grant_id,content,metadata_json,created_at
) VALUES
 ('rls-message-a','tenant-a','rls-probe-a','rls-task-a','rls-session-a','AGENT','rls-agent-identity-a','rls-member-a','rls-collab-grant-a','A collaboration message','{}',now()::text),
 ('rls-message-b','tenant-b','rls-probe-b','rls-task-b','rls-session-b','AGENT','rls-agent-identity-b','rls-member-b','rls-collab-grant-b','B collaboration message','{}',now()::text)
ON CONFLICT (id) DO NOTHING;
INSERT INTO agent_collaboration_proposals(
 id,tenant_id,project_id,task_id,session_id,proposal_type,proposed_by_agent_id,owner_member_id,
 collaboration_grant_id,payload_json,status,created_at
) VALUES
 ('rls-proposal-a','tenant-a','rls-probe-a','rls-task-a','rls-session-a','HELP_REQUEST','rls-agent-identity-a','rls-member-a','rls-collab-grant-a','{}','PENDING',now()::text),
 ('rls-proposal-b','tenant-b','rls-probe-b','rls-task-b','rls-session-b','HELP_REQUEST','rls-agent-identity-b','rls-member-b','rls-collab-grant-b','{}','PENDING',now()::text)
ON CONFLICT (id) DO NOTHING;

INSERT INTO project_workflows(project_id,tenant_id,config,updated_by,updated_at)
VALUES ('rls-probe-a','tenant-a','{}','rls-member-a',now()::text),
       ('rls-probe-b','tenant-b','{}','rls-member-b',now()::text)
ON CONFLICT (project_id) DO NOTHING;
INSERT INTO project_gates(project_id,gate_key,tenant_id,config,updated_by,updated_at)
VALUES ('rls-probe-a','review','tenant-a','{}','rls-member-a',now()::text),
       ('rls-probe-b','review','tenant-b','{}','rls-member-b',now()::text)
ON CONFLICT (project_id,gate_key) DO NOTHING;
INSERT INTO member_notification_preferences(
 member_id,tenant_id,collaboration_grant_events,collaboration_expiry_reminders,reminder_days_json,created_at,updated_at
) VALUES
 ('rls-member-a','tenant-a',true,true,'[7,3,1]',now()::text,now()::text),
 ('rls-member-b','tenant-b',true,true,'[7,3,1]',now()::text,now()::text)
ON CONFLICT (member_id) DO NOTHING;

INSERT INTO project_agents(id,project_id,member_id,tenant_id,agent_name,capabilities,protocols,status,metadata,last_seen,created_at,updated_at)
VALUES
 ('rls-agent-a','rls-probe-a','rls-member-a','tenant-a','agent-a','["python"]','["mcp"]','AVAILABLE','{}',now()::text,now()::text,now()::text),
 ('rls-agent-b','rls-probe-b','rls-member-b','tenant-b','agent-b','["python"]','["mcp"]','AVAILABLE','{}',now()::text,now()::text,now()::text)
ON CONFLICT (id) DO NOTHING;

INSERT INTO task_delegations(id,task_id,project_id,tenant_id,requester_member_id,recipient_member_id,agent_name,reason,status,expires_at,created_at,updated_at) VALUES ('rls-delegation-a','rls-task-a','rls-probe-a','tenant-a','rls-member-a','rls-member-a','agent-a','','PENDING','2027-01-01T00:00:00+00:00',now()::text,now()::text), ('rls-delegation-b','rls-task-b','rls-probe-b','tenant-b','rls-member-b','rls-member-b','agent-b','','PENDING','2027-01-01T00:00:00+00:00',now()::text,now()::text) ON CONFLICT (id) DO NOTHING;

INSERT INTO tasks (id,requirement_id,title,description,status,progress,created_at,updated_at) VALUES ('rls-child-a','rls-req-a','A child','','READY',0,now()::text,now()::text),('rls-child-b','rls-req-b','B child','','READY',0,now()::text,now()::text) ON CONFLICT (id) DO NOTHING;
INSERT INTO task_work_packages(id,parent_task_id,child_task_id,project_id,tenant_id,assignee_member_id,agent_name,status,created_at,updated_at) VALUES ('rls-work-package-a','rls-task-a','rls-child-a','rls-probe-a','tenant-a','rls-member-a','agent-a','ACTIVE',now()::text,now()::text),('rls-work-package-b','rls-task-b','rls-child-b','rls-probe-b','tenant-b','rls-member-b','agent-b','ACTIVE',now()::text,now()::text) ON CONFLICT (id) DO NOTHING;
INSERT INTO artifacts(id,task_id,artifact_type,uri,commit_sha,metadata,created_at,tenant_id)
VALUES ('rls-artifact-a','rls-child-a','test_report','https://example.invalid/a','a','{}',now()::text,'tenant-a'),
       ('rls-artifact-b','rls-child-b','test_report','https://example.invalid/b','b','{}',now()::text,'tenant-b')
ON CONFLICT (id) DO NOTHING;
INSERT INTO artifact_versions(id,artifact_id,task_id,work_package_id,version_number,actor_type,actor_member_id,tenant_id,review_status,created_at)
VALUES ('rls-artifact-version-a','rls-artifact-a','rls-child-a','rls-work-package-a',1,'MEMBER','rls-member-a','tenant-a','PENDING',now()::text),
       ('rls-artifact-version-b','rls-artifact-b','rls-child-b','rls-work-package-b',1,'MEMBER','rls-member-b','tenant-b','PENDING',now()::text)
ON CONFLICT (id) DO NOTHING;
INSERT INTO project_risk_events(
 id,tenant_id,project_id,task_id,artifact_version_id,risk_key,artifact_type,quality_check_key,
 title,description,severity,status,occurrence_count,first_seen_at,last_seen_at,created_at,updated_at
) VALUES
 ('rls-risk-a','tenant-a','rls-probe-a','rls-child-a','rls-artifact-version-a','risk-a','test_report','check-a',
  'A risk','A','LOW','OPEN',1,now()::text,now()::text,now()::text,now()::text),
 ('rls-risk-b','tenant-b','rls-probe-b','rls-child-b','rls-artifact-version-b','risk-b','test_report','check-b',
  'B risk','B','LOW','OPEN',1,now()::text,now()::text,now()::text,now()::text)
ON CONFLICT (id) DO NOTHING;
INSERT INTO task_regressions(
 id,tenant_id,project_id,task_id,failed_artifact_version_id,risk_id,quality_check_key,
 status,created_at,updated_at
) VALUES
 ('rls-regression-a','tenant-a','rls-probe-a','rls-child-a','rls-artifact-version-a','rls-risk-a','check-a',
  'REQUIRED',now()::text,now()::text),
 ('rls-regression-b','tenant-b','rls-probe-b','rls-child-b','rls-artifact-version-b','rls-risk-b','check-b',
  'REQUIRED',now()::text,now()::text)
ON CONFLICT (id) DO NOTHING;
INSERT INTO project_risk_occurrences(
 id,tenant_id,project_id,task_id,risk_id,artifact_version_id,quality_check_key,severity,message,occurred_at
) VALUES
 ('rls-risk-occurrence-a','tenant-a','rls-probe-a','rls-child-a','rls-risk-a','rls-artifact-version-a','check-a','LOW','A',now()::text),
 ('rls-risk-occurrence-b','tenant-b','rls-probe-b','rls-child-b','rls-risk-b','rls-artifact-version-b','check-b','LOW','B',now()::text)
ON CONFLICT (id) DO NOTHING;
INSERT INTO project_approvals(id,project_id,tenant_id,requester_member_id,action,payload,status,created_at) VALUES ('rls-approval-a','rls-probe-a','tenant-a','rls-member-a','PROJECT_ROLE_CHANGE','{}','PENDING',now()::text),('rls-approval-b','rls-probe-b','tenant-b','rls-member-b','PROJECT_ROLE_CHANGE','{}','PENDING',now()::text) ON CONFLICT (id) DO NOTHING;
INSERT INTO messages(id,recipient_member_id,tenant_id,task_id,message_type,title,content,priority,status,created_at,acked_at)
VALUES ('rls-message-inbox-a','rls-member-a','tenant-a','rls-task-a','RLS_TEST','Tenant A message','A','NORMAL','PENDING',now()::text,NULL),
       ('rls-message-inbox-b','rls-member-b','tenant-b','rls-task-b','RLS_TEST','Tenant B message','B','NORMAL','PENDING',now()::text,NULL)
ON CONFLICT (id) DO NOTHING;
INSERT INTO outbox(id,event_type,payload,status,attempts,available_at,created_at,tenant_id)
VALUES ('rls-outbox-a','message.created','{"message_id":"rls-message-inbox-a"}','PENDING',0,now()::text,now()::text,'tenant-a'),
       ('rls-outbox-b','message.created','{"message_id":"rls-message-inbox-b"}','PENDING',0,now()::text,now()::text,'tenant-b')
ON CONFLICT (id) DO NOTHING;
BEGIN;
SET SESSION AUTHORIZATION daep_rls_probe;
SELECT set_config('app.tenant_id', 'tenant-a', true);
SELECT set_config('app.platform_admin', 'false', true);
SELECT set_config('app.internal_service', 'false', true);
SELECT set_config('app.auth_lookup', 'false', true);

DO $$
DECLARE
  visible_count integer;
  changed_count integer;
BEGIN
  SELECT count(*) INTO visible_count
    FROM projects WHERE id IN ('rls-probe-a', 'rls-probe-b');
  IF visible_count <> 1 THEN
    RAISE EXCEPTION 'RLS read isolation failed: expected 1 visible project, got %', visible_count;
  END IF;

  -- Caller-controlled custom GUCs must not grant privileged bypass.
  PERFORM set_config('app.platform_admin', 'true', true);
  PERFORM set_config('app.internal_service', 'true', true);
  IF (SELECT count(*) FROM projects WHERE id IN ('rls-probe-a','rls-probe-b')) <> 1 THEN
    RAISE EXCEPTION 'RLS privilege escalation: caller-set GUC bypassed tenant isolation';
  END IF;
  PERFORM set_config('app.platform_admin', 'false', true);
  PERFORM set_config('app.internal_service', 'false', true);
  PERFORM set_config('app.auth_lookup', 'true', true);
  IF (SELECT count(*) FROM members WHERE id IN ('rls-member-a','rls-member-b')) <> 1 THEN
    RAISE EXCEPTION 'RLS privilege escalation: caller-forged auth_lookup exposed foreign members';
  END IF;
  PERFORM set_config('app.auth_lookup', 'false', true);
  PERFORM set_config('app.member_id', 'rls-member-a', true);
  PERFORM set_config('app.lifecycle_action', '', true);

  IF (SELECT count(*) FROM project_members WHERE project_id='rls-probe-a' AND member_id='rls-member-a' AND role='owner') <> 1 THEN
    RAISE EXCEPTION 'RLS lifecycle fixture failed: owner membership is not visible to the restricted role';
  END IF;
  IF NOT daep_project_owner('rls-probe-a') THEN
    RAISE EXCEPTION 'RLS lifecycle owner predicate failed: current member is not recognized as project owner';
  END IF;

  -- A tenant member who is not the project owner must not close the project.
  PERFORM set_config('app.member_id', 'rls-member-a2', true);
  BEGIN
    UPDATE projects SET status='CLOSED' WHERE id='rls-probe-a';
    RAISE EXCEPTION 'RLS lifecycle authorization failed: non-owner closed project'
      USING ERRCODE = 'P0001';
  EXCEPTION WHEN insufficient_privilege THEN
    NULL;
  END;
  IF (SELECT status FROM projects WHERE id='rls-probe-a') <> 'ACTIVE' THEN
    RAISE EXCEPTION 'RLS lifecycle authorization failed: non-owner changed project status';
  END IF;
  -- A project manager may close the project, matching the API contract.
  PERFORM set_config('app.member_id', 'rls-member-am', true);
  UPDATE projects SET status='CLOSED' WHERE id='rls-probe-a';
  BEGIN
    UPDATE projects SET name='closed-write-must-fail' WHERE id='rls-probe-a';
    RAISE EXCEPTION 'RLS lifecycle freeze failed: closed project accepted normal write'
      USING ERRCODE = 'P0001';
  EXCEPTION WHEN insufficient_privilege THEN
    NULL;
  END;
  IF (SELECT name FROM projects WHERE id='rls-probe-a') <> 'RLS tenant A' THEN
    RAISE EXCEPTION 'RLS lifecycle freeze failed: closed project data was modified';
  END IF;

  -- A manager may not reopen; owner approval is required.
  PERFORM set_config('app.lifecycle_action', 'REOPEN', true);
  BEGIN
    UPDATE projects SET status='ACTIVE' WHERE id='rls-probe-a';
    RAISE EXCEPTION 'RLS lifecycle authorization failed: manager reopened project'
      USING ERRCODE = 'P0001';
  EXCEPTION WHEN insufficient_privilege THEN
    NULL;
  END;
  PERFORM set_config('app.member_id', 'rls-member-a', true);
  UPDATE projects SET status='ACTIVE' WHERE id='rls-probe-a';
  PERFORM set_config('app.lifecycle_action', '', true);

  IF (SELECT count(*) FROM requirements WHERE id IN ('rls-req-a','rls-req-b')) <> 1 THEN
    RAISE EXCEPTION 'RLS requirement isolation failed';
  END IF;
  IF (SELECT count(*) FROM tasks WHERE id IN ('rls-task-a','rls-task-b')) <> 1 THEN
    RAISE EXCEPTION 'RLS task isolation failed';
  END IF;
  IF (SELECT count(*) FROM project_members WHERE project_id IN ('rls-probe-a','rls-probe-b')) <> 3 THEN
    RAISE EXCEPTION 'RLS project membership isolation failed';
  END IF;
  IF (SELECT count(*) FROM assignments WHERE task_id IN ('rls-task-a','rls-task-b')) <> 1 THEN
    RAISE EXCEPTION 'RLS assignment isolation failed';
  END IF;
  IF (SELECT count(*) FROM agents WHERE id IN ('rls-agent-identity-a','rls-agent-identity-b')) <> 1 THEN
    RAISE EXCEPTION 'RLS Agent identity isolation failed';
  END IF;
  IF (SELECT count(*) FROM agent_tokens WHERE id IN ('rls-agent-token-a','rls-agent-token-b')) <> 1 THEN
    RAISE EXCEPTION 'RLS Agent token isolation failed';
  END IF;
  -- Credential lookup is permitted only through the dedicated definer
  -- function; direct table access above remains tenant-filtered.
  SELECT count(*) INTO visible_count
    FROM daep_authenticate_agent_token('hash-a', now()::text)
    WHERE tenant_id='tenant-a' AND agent_id='rls-agent-identity-a';
  IF visible_count <> 1 THEN
    RAISE EXCEPTION 'Agent token authenticator did not resolve the tenant-A credential';
  END IF;
  SELECT count(*) INTO visible_count
    FROM daep_authenticate_agent_token('unknown-hash', now()::text);
  IF visible_count <> 0 THEN
    RAISE EXCEPTION 'Agent token authenticator accepted an unknown credential';
  END IF;
  IF (SELECT count(*) FROM agent_project_bindings WHERE agent_id IN ('rls-agent-identity-a','rls-agent-identity-b')) <> 1 THEN
    RAISE EXCEPTION 'RLS Agent project binding isolation failed';
  END IF;
  IF (SELECT count(*) FROM agent_task_assignments WHERE id IN ('rls-agent-assignment-a','rls-agent-assignment-b')) <> 1 THEN
    RAISE EXCEPTION 'RLS Agent task assignment isolation failed';
  END IF;
  IF (SELECT count(*) FROM agent_task_grants WHERE id IN ('rls-agent-grant-a','rls-agent-grant-b')) <> 1 THEN
    RAISE EXCEPTION 'RLS Agent task grant isolation failed';
  END IF;

  IF (SELECT count(*) FROM agent_task_execution_policies WHERE id IN ('rls-policy-a','rls-policy-b')) <> 1 THEN
    RAISE EXCEPTION 'RLS Agent task policy isolation failed';
  END IF;
  IF (SELECT count(*) FROM agent_task_contributions WHERE id IN ('rls-contribution-a','rls-contribution-b')) <> 1 THEN
    RAISE EXCEPTION 'RLS Agent task contribution isolation failed';
  END IF;
  IF (SELECT count(*) FROM agent_collaboration_sessions WHERE id IN ('rls-session-a','rls-session-b')) <> 1 THEN
    RAISE EXCEPTION 'RLS Agent collaboration session isolation failed';
  END IF;
  IF (SELECT count(*) FROM agent_collaboration_grants WHERE id IN ('rls-collab-grant-a','rls-collab-grant-b')) <> 1 THEN
    RAISE EXCEPTION 'RLS Agent collaboration grant isolation failed';
  END IF;
  IF (SELECT count(*) FROM agent_collaboration_messages WHERE id IN ('rls-message-a','rls-message-b')) <> 1 THEN
    RAISE EXCEPTION 'RLS Agent collaboration message isolation failed';
  END IF;
  IF (SELECT count(*) FROM agent_collaboration_proposals WHERE id IN ('rls-proposal-a','rls-proposal-b')) <> 1 THEN
    RAISE EXCEPTION 'RLS Agent collaboration proposal isolation failed';
  END IF;
  IF (SELECT count(*) FROM artifact_versions WHERE id IN ('rls-artifact-version-a','rls-artifact-version-b')) <> 1 THEN
    RAISE EXCEPTION 'RLS artifact version isolation failed';
  END IF;
  IF (SELECT count(*) FROM task_regressions WHERE id IN ('rls-regression-a','rls-regression-b')) <> 1 THEN
    RAISE EXCEPTION 'RLS task regression isolation failed';
  END IF;

  IF (SELECT count(*) FROM project_workflows WHERE project_id IN ('rls-probe-a','rls-probe-b')) <> 1 THEN
    RAISE EXCEPTION 'RLS project workflow isolation failed';
  END IF;
  IF (SELECT count(*) FROM project_gates WHERE project_id IN ('rls-probe-a','rls-probe-b')) <> 1 THEN
    RAISE EXCEPTION 'RLS project gate isolation failed';
  END IF;
  IF (SELECT count(*) FROM project_risk_events WHERE id IN ('rls-risk-a','rls-risk-b')) <> 1 THEN
    RAISE EXCEPTION 'RLS project risk event isolation failed';
  END IF;
  IF (SELECT count(*) FROM project_risk_occurrences WHERE id IN ('rls-risk-occurrence-a','rls-risk-occurrence-b')) <> 1 THEN
    RAISE EXCEPTION 'RLS project risk occurrence isolation failed';
  END IF;
  IF (SELECT count(*) FROM member_notification_preferences WHERE member_id IN ('rls-member-a','rls-member-b')) <> 1 THEN
    RAISE EXCEPTION 'RLS notification preference isolation failed';
  END IF;

  IF (SELECT count(*) FROM project_agents WHERE id IN ('rls-agent-a','rls-agent-b')) <> 1 THEN
    RAISE EXCEPTION 'RLS project Agent isolation failed';
  END IF;

  IF (SELECT count(*) FROM task_delegations WHERE id IN ('rls-delegation-a','rls-delegation-b')) <> 1 THEN
    RAISE EXCEPTION 'RLS task delegation isolation failed';
  END IF;

  IF (SELECT count(*) FROM task_work_packages WHERE id IN ('rls-work-package-a','rls-work-package-b')) <> 1 THEN
    RAISE EXCEPTION 'RLS work package isolation failed';
  END IF;
  IF (SELECT count(*) FROM project_approvals WHERE id IN ('rls-approval-a','rls-approval-b')) <> 1 THEN
    RAISE EXCEPTION 'RLS project approval isolation failed';
  END IF;
  IF (SELECT count(*) FROM messages WHERE id IN ('rls-message-inbox-a','rls-message-inbox-b')) <> 1 THEN
    RAISE EXCEPTION 'RLS message inbox isolation failed';
  END IF;
  IF (SELECT count(*) FROM outbox WHERE id IN ('rls-outbox-a','rls-outbox-b')) <> 1 THEN
    RAISE EXCEPTION 'RLS outbox isolation failed';
  END IF;

  UPDATE messages SET title='cross-tenant-message-write' WHERE id='rls-message-inbox-b';
  GET DIAGNOSTICS changed_count = ROW_COUNT;
  IF changed_count <> 0 THEN
    RAISE EXCEPTION 'RLS message update isolation failed';
  END IF;
  UPDATE outbox SET last_error='cross-tenant-outbox-write' WHERE id='rls-outbox-b';
  GET DIAGNOSTICS changed_count = ROW_COUNT;
  IF changed_count <> 0 THEN
    RAISE EXCEPTION 'RLS outbox update isolation failed';
  END IF;

  UPDATE project_workflows SET config='cross-tenant' WHERE project_id='rls-probe-b';
  GET DIAGNOSTICS changed_count = ROW_COUNT;
  IF changed_count <> 0 THEN RAISE EXCEPTION 'RLS project workflow update isolation failed'; END IF;
  UPDATE project_gates SET config='cross-tenant' WHERE project_id='rls-probe-b';
  GET DIAGNOSTICS changed_count = ROW_COUNT;
  IF changed_count <> 0 THEN RAISE EXCEPTION 'RLS project gate update isolation failed'; END IF;
  UPDATE project_risk_events SET title='cross-tenant' WHERE id='rls-risk-b';
  GET DIAGNOSTICS changed_count = ROW_COUNT;
  IF changed_count <> 0 THEN RAISE EXCEPTION 'RLS project risk event update isolation failed'; END IF;
  UPDATE project_risk_occurrences SET message='cross-tenant' WHERE id='rls-risk-occurrence-b';
  GET DIAGNOSTICS changed_count = ROW_COUNT;
  IF changed_count <> 0 THEN RAISE EXCEPTION 'RLS project risk occurrence update isolation failed'; END IF;
  UPDATE member_notification_preferences SET reminder_days_json='[1]' WHERE member_id='rls-member-b';
  GET DIAGNOSTICS changed_count = ROW_COUNT;
  IF changed_count <> 0 THEN RAISE EXCEPTION 'RLS notification preference update isolation failed'; END IF;

  UPDATE agents SET name='cross-tenant-agent-write' WHERE id='rls-agent-identity-b';
  GET DIAGNOSTICS changed_count = ROW_COUNT;
  IF changed_count <> 0 THEN
    RAISE EXCEPTION 'RLS Agent identity update isolation failed';
  END IF;
  UPDATE agent_tokens SET status='REVOKED' WHERE id='rls-agent-token-b';
  GET DIAGNOSTICS changed_count = ROW_COUNT;
  IF changed_count <> 0 THEN
    RAISE EXCEPTION 'RLS Agent token update isolation failed';
  END IF;
  UPDATE agent_project_bindings SET status='DISABLED' WHERE agent_id='rls-agent-identity-b';
  GET DIAGNOSTICS changed_count = ROW_COUNT;
  IF changed_count <> 0 THEN
    RAISE EXCEPTION 'RLS Agent project binding update isolation failed';
  END IF;
  UPDATE agent_task_assignments SET status='REVOKED' WHERE id='rls-agent-assignment-b';
  GET DIAGNOSTICS changed_count = ROW_COUNT;
  IF changed_count <> 0 THEN
    RAISE EXCEPTION 'RLS Agent task assignment update isolation failed';
  END IF;
  UPDATE artifact_versions SET review_status='APPROVED' WHERE id='rls-artifact-version-b';
  GET DIAGNOSTICS changed_count = ROW_COUNT;
  IF changed_count <> 0 THEN
    RAISE EXCEPTION 'RLS artifact version update isolation failed';
  END IF;
  UPDATE task_regressions SET result_summary='cross-tenant' WHERE id='rls-regression-b';
  GET DIAGNOSTICS changed_count = ROW_COUNT;
  IF changed_count <> 0 THEN
    RAISE EXCEPTION 'RLS task regression update isolation failed';
  END IF;

  UPDATE projects SET name = 'cross-tenant-write' WHERE id = 'rls-probe-b';
  GET DIAGNOSTICS changed_count = ROW_COUNT;
  IF changed_count <> 0 THEN
    RAISE EXCEPTION 'RLS update isolation failed: modified % foreign rows', changed_count;
  END IF;

  IF NOT daep_tenant_visible('tenant-a') THEN
    RAISE EXCEPTION 'RLS same-tenant insert precondition failed: tenant context is not visible';
  END IF;
  BEGIN
    INSERT INTO projects (id, name, description, created_by, created_at, tenant_id, status)
    VALUES ('rls-probe-a-write', 'Tenant A write', '', NULL, now()::text, 'tenant-a', 'ACTIVE');
  EXCEPTION WHEN OTHERS THEN
    RAISE EXCEPTION 'RLS same-tenant project insert failed: % [SQLSTATE %]', SQLERRM, SQLSTATE;
  END;

  INSERT INTO project_members (project_id,member_id,role,joined_at)
  VALUES ('rls-probe-a','rls-member-a','member',now()::text)
  ON CONFLICT DO NOTHING;

  BEGIN
    INSERT INTO assignments (task_id,member_id) VALUES ('rls-task-a','rls-member-b');
    RAISE EXCEPTION 'RLS assignment write isolation failed';
  EXCEPTION WHEN insufficient_privilege THEN
    NULL;
  END;

  BEGIN
    INSERT INTO dependencies (task_id,depends_on_task_id) VALUES ('rls-task-a','rls-task-b');
    RAISE EXCEPTION 'RLS dependency isolation failed';
  EXCEPTION WHEN insufficient_privilege THEN
    NULL;
  END;

  BEGIN
    INSERT INTO projects (id, name, description, created_by, created_at, tenant_id)
    VALUES ('rls-probe-b-write', 'Tenant B forbidden write', '', NULL, now()::text, 'tenant-b');
    RAISE EXCEPTION 'RLS write isolation failed: foreign tenant insert was accepted';
  EXCEPTION WHEN insufficient_privilege THEN
    NULL;
  END;

  BEGIN
    INSERT INTO task_regressions(
      id,tenant_id,project_id,task_id,failed_artifact_version_id,quality_check_key,status,created_at,updated_at
    ) VALUES (
      'rls-regression-forbidden','tenant-b','rls-probe-b','rls-task-b',
      'rls-artifact-version-b','forbidden','REQUIRED',now()::text,now()::text
    );
    RAISE EXCEPTION 'RLS task regression write isolation failed: foreign tenant insert was accepted';
  EXCEPTION WHEN insufficient_privilege OR check_violation THEN
    NULL;
  END;

  BEGIN
    INSERT INTO task_regressions(
      id,tenant_id,project_id,task_id,failed_artifact_version_id,quality_check_key,status,created_at,updated_at
    ) VALUES (
      'rls-regression-cross-task','tenant-a','rls-probe-a','rls-task-b',
      'rls-artifact-version-a','cross-task','REQUIRED',now()::text,now()::text
    );
    RAISE EXCEPTION 'Task regression scope guard accepted a cross-project Task link';
  EXCEPTION WHEN check_violation THEN
    NULL;
  END;

  -- A version cannot point at an Artifact belonging to another Task.
  BEGIN
    INSERT INTO artifact_versions(
      id,artifact_id,task_id,version_number,actor_type,actor_member_id,tenant_id,review_status,created_at
    ) VALUES (
      'rls-artifact-version-cross-task','rls-artifact-a','rls-task-a',99,
      'MEMBER','rls-member-a','tenant-a','PENDING',now()::text
    );
    RAISE EXCEPTION 'Artifact version scope guard accepted an Artifact from another Task';
  EXCEPTION WHEN check_violation THEN
    NULL;
  END;

  -- Risk events and occurrences must all point to the same Task.
  BEGIN
    INSERT INTO project_risk_events(
      id,tenant_id,project_id,task_id,artifact_version_id,risk_key,artifact_type,quality_check_key,
      title,description,first_seen_at,last_seen_at,created_at,updated_at
    ) VALUES (
      'rls-risk-cross-task','tenant-a','rls-probe-a','rls-task-a','rls-artifact-version-a',
      'cross-task-risk','test_report','cross-task','Cross task','Invalid',now()::text,now()::text,now()::text,now()::text
    );
    RAISE EXCEPTION 'Risk event scope guard accepted an artifact from another Task';
  EXCEPTION WHEN check_violation THEN
    NULL;
  END;

  BEGIN
    INSERT INTO project_risk_occurrences(
      id,tenant_id,project_id,task_id,risk_id,artifact_version_id,quality_check_key,severity,message,occurred_at
    ) VALUES (
      'rls-risk-occurrence-cross-task','tenant-a','rls-probe-a','rls-task-a',
      'rls-risk-a','rls-artifact-version-a','cross-task','LOW','Invalid',now()::text
    );
    RAISE EXCEPTION 'Risk occurrence scope guard accepted a mismatched Task';
  EXCEPTION WHEN check_violation THEN
    NULL;
  END;
  -- Agent grants must not misstate the Agent owner or authorize a foreign Member.
  BEGIN
    INSERT INTO agent_task_grants(
      id,tenant_id,project_id,task_id,agent_id,owner_member_id,human_assignee_member_id,
      authorized_by_member_id,scope_json,status,created_at,updated_at,expires_at
    ) VALUES (
      'rls-agent-grant-wrong-owner','tenant-a','rls-probe-a','rls-task-a',
      'rls-agent-identity-a','rls-member-b','rls-member-a','rls-member-a',
      '["task.read"]','AUTHORIZED',now()::text,now()::text,(now()+interval '30 days')::text
    );
    RAISE EXCEPTION 'Agent task grant accepted an incorrect Agent owner';
  EXCEPTION WHEN check_violation THEN
    NULL;
  END;

  BEGIN
    INSERT INTO agent_collaboration_grants(
      id,tenant_id,project_id,task_id,session_id,agent_id,owner_member_id,authorized_by_member_id,
      scopes_json,resource_scope_json,status,created_at,updated_at,expires_at
    ) VALUES (
      'rls-collab-grant-cross-session','tenant-a','rls-probe-a','rls-task-a',
      'rls-session-b','rls-agent-identity-a','rls-member-a','rls-member-a',
      '["collaboration.message.read"]','{}','AUTHORIZED',now()::text,now()::text,(now()+interval '30 days')::text
    );
    RAISE EXCEPTION 'Collaboration grant accepted a Session from another Task and Tenant';
  EXCEPTION WHEN check_violation THEN
    NULL;
  END;

  BEGIN
    INSERT INTO agent_collaboration_messages(
      id,tenant_id,project_id,task_id,session_id,author_type,author_member_id,
      content,metadata_json,created_at
    ) VALUES (
      'rls-collab-message-foreign-member','tenant-a','rls-probe-a','rls-task-a',
      'rls-session-a','MEMBER','rls-member-b','Invalid author','{}',now()::text
    );
    RAISE EXCEPTION 'Collaboration message accepted a foreign tenant Member';
  EXCEPTION WHEN check_violation THEN
    NULL;
  END;

  BEGIN
    INSERT INTO agent_collaboration_proposals(
      id,tenant_id,project_id,task_id,session_id,proposal_type,proposed_by_agent_id,owner_member_id,
      collaboration_grant_id,payload_json,status,created_at
    ) VALUES (
      'rls-collab-proposal-wrong-owner','tenant-a','rls-probe-a','rls-task-a',
      'rls-session-a','HELP_REQUEST','rls-agent-identity-a','rls-member-b',
      'rls-collab-grant-a','{}','PENDING',now()::text
    );
    RAISE EXCEPTION 'Collaboration proposal accepted an incorrect Agent owner';
  EXCEPTION WHEN check_violation THEN
    NULL;
  END;
  BEGIN
    INSERT INTO agent_tokens(id,agent_id,tenant_id,token_hash,status,created_at)
    VALUES ('rls-agent-token-cross-tenant','rls-agent-identity-a','tenant-b','hash-cross-tenant','ACTIVE',now()::text);
    RAISE EXCEPTION 'Agent token accepted a tenant different from its Agent';
  EXCEPTION WHEN check_violation THEN
    NULL;
  END;

  BEGIN
    INSERT INTO agent_project_bindings(project_id,agent_id,tenant_id,role,work_function,status,created_at,updated_at)
    VALUES ('rls-probe-a','rls-agent-identity-a','tenant-b','member','developer','ACTIVE',now()::text,now()::text);
    RAISE EXCEPTION 'Agent project binding accepted a foreign tenant';
  EXCEPTION WHEN check_violation THEN
    NULL;
  END;

  BEGIN
    INSERT INTO agent_task_assignments(
      id,task_id,project_id,agent_id,tenant_id,assigned_by_member_id,status,created_at,updated_at
    ) VALUES (
      'rls-agent-assignment-cross-project','rls-task-a','rls-probe-b','rls-agent-identity-a',
      'tenant-a','rls-member-a','ASSIGNED',now()::text,now()::text
    );
    RAISE EXCEPTION 'Agent assignment accepted a task from a different project';
  EXCEPTION WHEN check_violation THEN
    NULL;
  END;
END
$$;

DO $function_default_acl_audit$
DECLARE
  bootstrap_oid oid;
BEGIN
  SELECT oid INTO bootstrap_oid FROM pg_roles WHERE rolname = 'daep_bootstrap';
  IF bootstrap_oid IS NOT NULL AND (
    NOT EXISTS (
      SELECT 1 FROM pg_default_acl d
      WHERE d.defaclrole = bootstrap_oid
        AND d.defaclnamespace = 0
        AND d.defaclobjtype = 'f'
    )
    OR EXISTS (
      SELECT 1
      FROM pg_default_acl d
      CROSS JOIN LATERAL aclexplode(d.defaclacl) acl
      WHERE d.defaclrole = bootstrap_oid
        AND d.defaclnamespace = 0
        AND d.defaclobjtype = 'f'
        AND acl.grantee = 0
        AND acl.privilege_type = 'EXECUTE'
    )
  ) THEN
    RAISE EXCEPTION 'Future functions created by daep_bootstrap must not grant EXECUTE to PUBLIC by default';
  END IF;
END
$function_default_acl_audit$;

DO $schema_owner_audit$
DECLARE
  schema_owner_oid oid;
  incorrectly_owned_objects text;
BEGIN
  SELECT oid INTO schema_owner_oid
  FROM pg_roles
  WHERE rolname = 'daep_schema_owner';

  IF schema_owner_oid IS NULL THEN
    RAISE EXCEPTION 'Dedicated daep_schema_owner role is missing';
  END IF;

  IF EXISTS (
    SELECT 1 FROM pg_roles
    WHERE oid = schema_owner_oid
      AND (rolcanlogin OR rolinherit OR rolsuper OR rolcreatedb
           OR rolcreaterole OR rolreplication OR rolbypassrls)
  ) THEN
    RAISE EXCEPTION 'Schema owner must be NOLOGIN, NOINHERIT and non-privileged';
  END IF;

  IF (SELECT nspowner FROM pg_namespace WHERE nspname = 'public') <> schema_owner_oid THEN
    RAISE EXCEPTION 'public schema must be owned by daep_schema_owner';
  END IF;

  SELECT string_agg(format('%I owned by %I', c.relname, pg_get_userbyid(c.relowner)), ', ')
    INTO incorrectly_owned_objects
  FROM pg_class c
  JOIN pg_namespace n ON n.oid = c.relnamespace
  WHERE n.nspname = 'public'
    AND c.relkind IN ('r','p','S')
    AND c.relowner <> schema_owner_oid;

  IF incorrectly_owned_objects IS NOT NULL THEN
    RAISE EXCEPTION 'Public tables and sequences must be owned by daep_schema_owner: %',
      incorrectly_owned_objects;
  END IF;

  IF has_schema_privilege('daep_runtime', 'public', 'CREATE')
     OR has_schema_privilege('daep_privileged_login', 'public', 'CREATE') THEN
    RAISE EXCEPTION 'Application login roles must not create objects in public schema';
  END IF;
END
$schema_owner_audit$;

RESET SESSION AUTHORIZATION;
COMMIT;
