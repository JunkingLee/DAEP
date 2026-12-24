#!/bin/sh
set -eu

: "${DAEP_BACKUP_FILE:?Set DAEP_BACKUP_FILE to a verified custom-format dump}"
: "${DAEP_CONFIRM_RESTORE:?Set DAEP_CONFIRM_RESTORE=YES after preparing an EMPTY target database}"
[ "$DAEP_CONFIRM_RESTORE" = YES ] || { echo "Restore not confirmed" >&2; exit 2; }
[ -s "$DAEP_BACKUP_FILE" ] || { echo "Backup file missing or empty" >&2; exit 2; }
[ -f "$DAEP_BACKUP_FILE.sha256" ] || { echo "Checksum sidecar missing; refusing restore" >&2; exit 2; }
(cd "$(dirname "$DAEP_BACKUP_FILE")" && sha256sum -c "$(basename "$DAEP_BACKUP_FILE").sha256")

compose=${DAEP_COMPOSE_FILE:-compose.production.yaml}
target=${DAEP_RESTORE_DATABASE:-daep_restore}

if [ -n "${DAEP_RESTORE_DATABASE_URL:-}" ]; then
  command -v psql >/dev/null 2>&1 || { echo "psql is required" >&2; exit 2; }
  command -v pg_restore >/dev/null 2>&1 || { echo "pg_restore is required" >&2; exit 2; }
  : "${DAEP_SOURCE_DATABASE:?Set DAEP_SOURCE_DATABASE when using a direct restore URL}"
  actual_target=$(psql "$DAEP_RESTORE_DATABASE_URL" -v ON_ERROR_STOP=1 -Atqc "SELECT current_database()")
  [ "$actual_target" = "$target" ] || {
    echo "Restore URL database mismatch: expected $target, connected to $actual_target" >&2
    exit 2
  }
  source_db=$DAEP_SOURCE_DATABASE
  run_psql() { psql "$DAEP_RESTORE_DATABASE_URL" "$@"; }
else
  command -v docker >/dev/null 2>&1 || { echo "docker is required" >&2; exit 2; }
  source_db=${DAEP_SOURCE_DATABASE:-$(docker compose -f "$compose" exec -T postgres printenv POSTGRES_DB | tr -d "\r")}
  run_psql() { docker compose -f "$compose" exec -T postgres psql -U daep_bootstrap -d "$target" "$@"; }
fi

[ "$target" != "$source_db" ] || {
  echo "Refusing to restore into the configured source database" >&2
  exit 2
}

if [ -n "${DAEP_RESTORE_DATABASE_URL:-}" ]; then
  pg_restore --list "$DAEP_BACKUP_FILE" >/dev/null
else
  docker compose -f "$compose" exec -T postgres pg_restore --list < "$DAEP_BACKUP_FILE" >/dev/null
fi

object_count=$(run_psql -v ON_ERROR_STOP=1 -Atqc "
    SELECT count(*) FROM (
      SELECT c.oid::text AS object_id
      FROM pg_class c
      JOIN pg_namespace n ON n.oid = c.relnamespace
      WHERE n.nspname NOT IN ('pg_catalog', 'information_schema')
        AND n.nspname NOT LIKE 'pg_toast%'
        AND c.relkind IN ('r', 'p', 'v', 'm', 'S', 'f')
      UNION ALL
      SELECT p.oid::text
      FROM pg_proc p
      JOIN pg_namespace n ON n.oid = p.pronamespace
      WHERE n.nspname NOT IN ('pg_catalog', 'information_schema')
        AND n.nspname NOT LIKE 'pg_toast%'
      UNION ALL
      SELECT t.oid::text
      FROM pg_type t
      JOIN pg_namespace n ON n.oid = t.typnamespace
      WHERE n.nspname NOT IN ('pg_catalog', 'information_schema')
        AND n.nspname NOT LIKE 'pg_toast%'
      UNION ALL
      SELECT n.oid::text
      FROM pg_namespace n
      WHERE n.nspname NOT IN ('pg_catalog', 'information_schema', 'public')
        AND n.nspname NOT LIKE 'pg_toast%'
    ) existing_objects;
  ")
[ "$object_count" = "0" ] || {
  echo "Target database is not empty ($object_count objects); refusing restore" >&2
  exit 2
}

# Restore original owners and ACLs. Cluster-wide roles must already exist.
if [ -n "${DAEP_RESTORE_DATABASE_URL:-}" ]; then
  pg_restore --single-transaction --exit-on-error --dbname="$DAEP_RESTORE_DATABASE_URL" "$DAEP_BACKUP_FILE"
else
  docker compose -f "$compose" exec -T postgres pg_restore \
    -U daep_bootstrap -d "$target" \
    --single-transaction --exit-on-error < "$DAEP_BACKUP_FILE"
fi

run_psql -v ON_ERROR_STOP=1 <<'SQL'
GRANT daep_privileged TO daep_privileged_login;
GRANT USAGE ON SCHEMA public TO daep_runtime, daep_privileged_login;
REVOKE CREATE ON SCHEMA public FROM PUBLIC, daep_runtime, daep_privileged_login;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO daep_runtime, daep_privileged_login;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO daep_runtime, daep_privileged_login;
SELECT 'REVOKE ALL ON public.self_registration_limits FROM daep_runtime'
WHERE to_regclass('public.self_registration_limits') IS NOT NULL \gexec
ALTER SCHEMA public OWNER TO daep_schema_owner;
SQL

echo "Restore completed. Validate schema, API behavior, and RLS before switching traffic."
