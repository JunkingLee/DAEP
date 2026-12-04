#!/bin/sh
set -eu
: "${DAEP_BACKUP_DIR:?Set DAEP_BACKUP_DIR to a protected backup directory}"
mkdir -p "$DAEP_BACKUP_DIR"
umask 077
stamp=$(date -u +%Y%m%dT%H%M%SZ)
file="$DAEP_BACKUP_DIR/daep-$stamp.dump"
globals="$DAEP_BACKUP_DIR/daep-$stamp-globals.sql"
compose=${DAEP_COMPOSE_FILE:-compose.production.yaml}

if [ -n "${DAEP_BACKUP_DATABASE_URL:-}" ]; then
  command -v pg_dump >/dev/null 2>&1 || { echo "pg_dump is required" >&2; exit 2; }
  command -v pg_dumpall >/dev/null 2>&1 || { echo "pg_dumpall is required" >&2; exit 2; }
  command -v pg_restore >/dev/null 2>&1 || { echo "pg_restore is required" >&2; exit 2; }
  pg_dump --format=custom "$DAEP_BACKUP_DATABASE_URL" > "$file"
  pg_dumpall --globals-only --no-role-passwords --dbname="$DAEP_BACKUP_DATABASE_URL" > "$globals"
  pg_restore --list "$file" >/dev/null
else
  : "${DAEP_BACKUP_DB_PASSWORD:?Set DAEP_BACKUP_DB_PASSWORD for the dedicated backup role}"
  docker compose -f "$compose" exec -T postgres sh -ec '
    export PGPASSWORD="$DAEP_BACKUP_DB_PASSWORD"
    pg_dump -U daep_backup -d "$POSTGRES_DB" -Fc
  ' > "$file"
  docker compose -f "$compose" exec -T postgres sh -ec '
    export PGPASSWORD="$DAEP_BACKUP_DB_PASSWORD"
    pg_dumpall -U daep_backup -d "$POSTGRES_DB" --globals-only --no-role-passwords
  ' > "$globals"
  docker compose -f "$compose" exec -T postgres pg_restore --list < "$file" >/dev/null
fi

test -s "$file"
test -s "$globals"
if grep -Eiq 'PASSWORD[[:space:]]+' "$globals"; then
  echo "Globals export unexpectedly contains role password clauses" >&2
  exit 2
fi
(cd "$DAEP_BACKUP_DIR" && sha256sum "$(basename "$file")" "$(basename "$globals")" > "$(basename "$file").sha256")
chmod 600 "$file" "$globals" "$file.sha256"
printf 'Backup created: %s\n' "$file"
printf 'Checksum: %s\n' "$(cut -d ' ' -f 1 "$file.sha256")"
