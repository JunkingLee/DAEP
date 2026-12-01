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
  pg_dumpall --globals-only --dbname="$DAEP_BACKUP_DATABASE_URL" > "$globals"
else
  docker compose -f "$compose" exec -T postgres sh -ec 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc' > "$file"
  docker compose -f "$compose" exec -T postgres sh -ec 'pg_dumpall -U "$POSTGRES_USER" --globals-only' > "$globals"
  docker compose -f "$compose" exec -T postgres pg_restore --list < "$file" >/dev/null
fi

test -s "$file"
test -s "$globals"
if [ -n "${DAEP_BACKUP_DATABASE_URL:-}" ]; then
  pg_restore --list "$file" >/dev/null
fi
(cd "$DAEP_BACKUP_DIR" && sha256sum "$(basename "$file")" "$(basename "$globals")" > "$(basename "$file").sha256")
chmod 600 "$file" "$globals" "$file.sha256"
printf 'Backup created: %s\n' "$file"
printf 'Checksum: %s\n' "$(cut -d ' ' -f 1 "$file.sha256")"
