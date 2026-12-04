#!/usr/bin/env bash
set -euo pipefail

: "${DATABASE_URL:?DATABASE_URL must identify the isolated PostgreSQL 17 CI database}"
: "${PGHOST:=127.0.0.1}"
: "${PGPORT:=5432}"
: "${PGUSER:=postgres}"
: "${PGPASSWORD:?PGPASSWORD must be set for the CI administrator}"

tmpdir=$(mktemp -d)
dump="$tmpdir/backup.dump"
globals="$tmpdir/globals.sql"
probe_sql="$tmpdir/probe.sql"
backup_password="ci-backup-role-password"

cleanup() {
  psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -c "DROP TABLE IF EXISTS public.daep_backup_rls_probe, public.daep_backup_future_probe" >/dev/null 2>&1 || true
  psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -c "DROP SEQUENCE IF EXISTS public.daep_backup_sequence_probe" >/dev/null 2>&1 || true
  psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -c "DROP DATABASE IF EXISTS daep_backup_scope_probe" >/dev/null 2>&1 || true
  psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -c "DROP OWNED BY daep_backup" >/dev/null 2>&1 || true
  psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -c "DROP ROLE IF EXISTS daep_backup" >/dev/null 2>&1 || true
  rm -rf "$tmpdir"
}
trap cleanup EXIT

# Build the target database objects before provisioning so the script must
# grant access to existing objects, not just future migration objects.
psql "$DATABASE_URL" -v ON_ERROR_STOP=1 <<SQL
CREATE TABLE public.daep_backup_rls_probe (
  tenant_id text NOT NULL,
  payload text NOT NULL
);
ALTER TABLE public.daep_backup_rls_probe ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.daep_backup_rls_probe FORCE ROW LEVEL SECURITY;
CREATE POLICY daep_backup_rls_probe_tenant
  ON public.daep_backup_rls_probe
  USING (tenant_id = current_setting('app.tenant_id', true));
INSERT INTO public.daep_backup_rls_probe VALUES
  ('tenant-a', 'backup-probe-tenant-a'),
  ('tenant-b', 'backup-probe-tenant-b');
CREATE SEQUENCE public.daep_backup_sequence_probe;
SQL
psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -c "DROP DATABASE IF EXISTS daep_backup_scope_probe"
psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -c "CREATE DATABASE daep_backup_scope_probe"
psql "host=$PGHOST port=$PGPORT user=$PGUSER dbname=daep_backup_scope_probe" -v ON_ERROR_STOP=1 <<SQL
CREATE TABLE public.daep_backup_scope_probe (payload text NOT NULL);
INSERT INTO public.daep_backup_scope_probe VALUES ('must-not-be-readable');
SQL

export DAEP_BACKUP_DB_PASSWORD="$backup_password"
python deploy/postgres/ensure-backup-role.py
# Simulate legacy cluster-wide read/write memberships. Reconciliation must
# remove both and replace them with explicit grants inside the DAEP database.
psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -c "GRANT pg_read_all_data, pg_write_all_data TO daep_backup"
python deploy/postgres/ensure-backup-role.py

# Future migration objects created as daep_bootstrap must inherit scoped SELECT.
psql "$DATABASE_URL" -v ON_ERROR_STOP=1 <<SQL
GRANT CREATE ON SCHEMA public TO daep_bootstrap;
SET ROLE daep_bootstrap;
CREATE TABLE public.daep_backup_future_probe (payload text NOT NULL);
RESET ROLE;
REVOKE CREATE ON SCHEMA public FROM daep_bootstrap;
SQL

backup_url="postgresql://daep_backup:$backup_password@$PGHOST:$PGPORT/daep_ci"
PGPASSWORD="$backup_password" pg_dump --format=custom --file="$dump" "$backup_url"

PGPASSWORD="$backup_password" pg_dumpall \
  --globals-only --no-role-passwords --database=daep_ci \
  --host="$PGHOST" --port="$PGPORT" --username=daep_backup > "$globals"

pg_restore --data-only --table=daep_backup_rls_probe --file="$probe_sql" "$dump"
grep -q 'backup-probe-tenant-a' "$probe_sql"
grep -q 'backup-probe-tenant-b' "$probe_sql"

grep -q 'CREATE ROLE daep_backup' "$globals"
grep -Eiq 'ALTER ROLE daep_backup WITH .*BYPASSRLS' "$globals"
if grep -Eiq 'GRANT pg_(read|write)_all_data TO daep_backup' "$globals"; then
  echo "globals export unexpectedly contains cluster-wide data role memberships" >&2
  exit 1
fi
if grep -Eiq 'PASSWORD[[:space:]]+' "$globals"; then
  echo "globals export unexpectedly contains role password clauses" >&2
  exit 1
fi

role_flags=$(psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -Atqc \
  "SELECT rolsuper::int || ':' || rolcreatedb::int || ':' || rolcreaterole::int || ':' || rolreplication::int || ':' || rolbypassrls::int FROM pg_roles WHERE rolname='daep_backup'")
test "$role_flags" = "0:0:0:0:1"
membership_set=$(psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -Atqc \
  "SELECT string_agg(parent.rolname, ',' ORDER BY parent.rolname) FROM pg_auth_members membership JOIN pg_roles parent ON parent.oid=membership.roleid JOIN pg_roles member ON member.oid=membership.member WHERE member.rolname='daep_backup'")
test -z "$membership_set"

# The role must not read a different database in the same PostgreSQL cluster.
scope_url="postgresql://daep_backup:$backup_password@$PGHOST:$PGPORT/daep_backup_scope_probe"
PGPASSWORD="$backup_password" psql "$scope_url" -v ON_ERROR_STOP=1 \
  -Atqc "SELECT current_database()" | grep -qx "daep_backup_scope_probe"
if PGPASSWORD="$backup_password" psql "$scope_url" -v ON_ERROR_STOP=1 \
  -Atqc "SELECT payload FROM public.daep_backup_scope_probe" >/dev/null 2>&1; then
  echo "backup role unexpectedly read data from another database" >&2
  exit 1
fi
# The role must also receive grants for objects created by future migrations.
PGPASSWORD="$backup_password" psql "$backup_url" -v ON_ERROR_STOP=1 \
  -Atqc "SELECT count(*) FROM public.daep_backup_future_probe" >/dev/null

if PGPASSWORD="$backup_password" psql "$backup_url" -v ON_ERROR_STOP=1 \
  -c "CREATE DATABASE daep_backup_forbidden" >/dev/null 2>&1; then
  echo "backup role unexpectedly created a database" >&2
  exit 1
fi
if PGPASSWORD="$backup_password" psql "$backup_url" -v ON_ERROR_STOP=1 \
  -c "CREATE ROLE daep_backup_forbidden" >/dev/null 2>&1; then
  echo "backup role unexpectedly created a role" >&2
  exit 1
fi

echo "Least-privilege backup role PostgreSQL 17 integration checks passed."
