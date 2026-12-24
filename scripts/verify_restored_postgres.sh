#!/bin/sh
set -eu

compose=${DAEP_COMPOSE_FILE:-compose.production.yaml}
target=${DAEP_RESTORE_DATABASE:-daep_restore}
: "${DAEP_RESTORE_DATABASE:?Set DAEP_RESTORE_DATABASE to the isolated restored database}"

command -v alembic >/dev/null 2>&1 || { echo "alembic is required; install project requirements first" >&2; exit 2; }
command -v psql >/dev/null 2>&1 || { echo "psql is required" >&2; exit 2; }

if [ -n "${DAEP_RESTORE_DATABASE_URL:-}" ]; then
  command -v docker >/dev/null 2>&1 || true
else
  command -v docker >/dev/null 2>&1 || { echo "docker is required when DAEP_RESTORE_DATABASE_URL is unset" >&2; exit 2; }
fi

run_psql() {
  if [ -n "${DAEP_RESTORE_DATABASE_URL:-}" ]; then
    psql "$DAEP_RESTORE_DATABASE_URL" "$@"
  else
    docker compose -f "$compose" exec -T postgres psql -U daep_bootstrap -d "$target" "$@"
  fi
}

expected_head=$(alembic heads | awk 'NR == 1 { print $1 }')
[ -n "$expected_head" ] || { echo "Unable to determine Alembic head" >&2; exit 2; }

actual_head=$(run_psql -v ON_ERROR_STOP=1 -Atqc \
  "SELECT version_num FROM alembic_version")
[ "$actual_head" = "$expected_head" ] || {
  echo "Alembic revision mismatch: expected $expected_head, got $actual_head" >&2
  exit 1
}

result=$(run_psql -v ON_ERROR_STOP=1 -Atqc "
    SELECT
      NOT EXISTS (
        SELECT 1 FROM pg_class c
        JOIN pg_namespace n ON n.oid=c.relnamespace
        WHERE n.nspname='public' AND c.relkind IN ('r','p')
          AND c.relname <> 'alembic_version'
          AND (
            NOT c.relrowsecurity
            OR NOT c.relforcerowsecurity
            OR NOT EXISTS (
              SELECT 1 FROM pg_policy pol WHERE pol.polrelid=c.oid
            )
          )
      )
      AND (SELECT count(*) = 1 FROM pg_proc WHERE proname='daep_authenticate_member' AND prosecdef)
      AND (SELECT count(*) = 1 FROM pg_roles WHERE rolname='daep_runtime' AND rolcanlogin AND NOT rolbypassrls)
      AND (SELECT count(*) = 1 FROM pg_roles WHERE rolname='daep_privileged' AND NOT rolcanlogin AND NOT rolbypassrls)
      AND (SELECT count(*) = 1 FROM pg_roles WHERE rolname='daep_privileged_login' AND rolcanlogin AND NOT rolbypassrls)
      AND (SELECT count(*) = 1 FROM pg_roles WHERE rolname='daep_authenticator' AND NOT rolcanlogin AND rolbypassrls)
      AND pg_has_role('daep_privileged_login','daep_privileged','MEMBER')
      AND (SELECT NOT rolcanlogin AND NOT rolinherit AND NOT rolsuper
                    AND NOT rolcreatedb AND NOT rolcreaterole AND NOT rolreplication
                    AND NOT rolbypassrls
           FROM pg_roles WHERE rolname='daep_schema_owner')
      AND (SELECT NOT rolcanlogin AND NOT rolinherit AND NOT rolsuper
                    AND NOT rolcreatedb AND NOT rolcreaterole AND NOT rolreplication
                    AND rolbypassrls
           FROM pg_roles WHERE rolname='daep_lifecycle_guard')
      AND (SELECT prosecdef AND proowner='daep_lifecycle_guard'::regrole
           FROM pg_proc WHERE oid='public.daep_project_owner(text)'::regprocedure)
      AND (SELECT prosecdef AND proowner='daep_lifecycle_guard'::regrole
           FROM pg_proc WHERE oid='public.daep_project_manager_or_owner(text)'::regprocedure)
      AND (SELECT prosecdef AND proowner='daep_lifecycle_guard'::regrole
           FROM pg_proc WHERE oid='public.daep_enforce_project_lifecycle_owner()'::regprocedure)
      AND NOT EXISTS (
        SELECT 1 FROM pg_proc p
        JOIN pg_namespace n ON n.oid=p.pronamespace
        WHERE n.nspname='public' AND p.prosecdef
          AND (
            NOT EXISTS (SELECT 1 FROM unnest(COALESCE(p.proconfig, ARRAY[]::text[])) cfg WHERE cfg LIKE 'search_path=%')
            OR NOT EXISTS (SELECT 1 FROM unnest(COALESCE(p.proconfig, ARRAY[]::text[])) cfg WHERE cfg='row_security=off')
          )
      )
      AND NOT EXISTS (
        SELECT 1 FROM pg_namespace n
        CROSS JOIN LATERAL aclexplode(COALESCE(n.nspacl, acldefault('n', n.nspowner))) acl
        WHERE n.nspname='public' AND acl.grantee=0 AND acl.privilege_type='CREATE'
      )
      AND has_function_privilege('daep_runtime','public.daep_authenticate_member(text,text)','EXECUTE')
      AND has_function_privilege('daep_privileged_login','public.daep_authenticate_member(text,text)','EXECUTE')
      AND (SELECT nspowner = 'daep_schema_owner'::regrole FROM pg_namespace WHERE nspname='public')
      AND NOT EXISTS (
        SELECT 1 FROM pg_class c
        JOIN pg_namespace n ON n.oid=c.relnamespace
        WHERE n.nspname='public' AND c.relkind IN ('r','p','S')
          AND c.relowner <> 'daep_schema_owner'::regrole
      )
      AND (SELECT prosecdef AND proowner='daep_authenticator'::regrole
           FROM pg_proc WHERE oid='public.daep_authenticate_member(text,text)'::regprocedure)
      AND (SELECT count(*)=3 FROM pg_proc
           WHERE proname IN ('daep_project_owner','daep_project_manager_or_owner',
                             'daep_enforce_project_lifecycle_owner')
             AND prosecdef AND proowner='daep_lifecycle_guard'::regrole)
      AND NOT EXISTS (
        SELECT 1 FROM pg_proc p
        JOIN pg_namespace n ON n.oid=p.pronamespace
        CROSS JOIN LATERAL aclexplode(COALESCE(p.proacl, acldefault('f', p.proowner))) acl
        WHERE n.nspname='public' AND p.prosecdef
          AND acl.grantee=0 AND acl.privilege_type='EXECUTE'
      )
      AND NOT has_schema_privilege('daep_privileged_login','public','CREATE')
      AND NOT has_schema_privilege('daep_runtime','public','CREATE')
      AND NOT has_table_privilege('daep_runtime','public.self_registration_limits','SELECT,INSERT,UPDATE,DELETE')
      AND has_table_privilege('daep_privileged_login','public.self_registration_limits','SELECT')
      AND has_table_privilege('daep_privileged_login','public.self_registration_limits','INSERT')
      AND has_table_privilege('daep_privileged_login','public.self_registration_limits','UPDATE')
      AND has_table_privilege('daep_privileged_login','public.self_registration_limits','DELETE');
  ")
[ "$result" = "t" ] || {
  echo "Restored database failed schema, RLS, auth-function, or role validation" >&2
  exit 1
}

echo "PASS: restored database revision=$actual_head; required tables, forced RLS policies, schema/table/sequence owners, SECURITY DEFINER owners/ACLs, auth function, and role boundaries verified."
