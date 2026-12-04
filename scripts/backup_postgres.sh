#!/bin/sh
set -eu
: "${DAEP_BACKUP_DIR:?Set DAEP_BACKUP_DIR to a protected backup directory}"
mkdir -p "$DAEP_BACKUP_DIR"
umask 077
stamp=$(date -u +%Y%m%dT%H%M%SZ)
file="$DAEP_BACKUP_DIR/daep-$stamp.dump"
globals="$DAEP_BACKUP_DIR/daep-$stamp-globals.sql"
compose=${DAEP_COMPOSE_FILE:-compose.production.yaml}

# Build and validate the complete backup set away from its published names.
# A failed dump/export/checksum must never leave a plausible partial artifact.
tmpdir=$(mktemp -d "$DAEP_BACKUP_DIR/.daep-backup.XXXXXX")
cleanup() {
  rm -rf "$tmpdir"
}
trap cleanup EXIT
trap 'exit 129' HUP
trap 'exit 130' INT
trap 'exit 143' TERM
tmp_dump="$tmpdir/daep-$stamp.dump"
tmp_globals="$tmpdir/daep-$stamp-globals.sql"
tmp_checksum="$tmp_dump.sha256"

if [ -n "${DAEP_BACKUP_DATABASE_URL:-}" ]; then
  command -v pg_dump >/dev/null 2>&1 || { echo "pg_dump is required" >&2; exit 2; }
  command -v pg_dumpall >/dev/null 2>&1 || { echo "pg_dumpall is required" >&2; exit 2; }
  command -v pg_restore >/dev/null 2>&1 || { echo "pg_restore is required" >&2; exit 2; }
  pg_dump --format=custom "$DAEP_BACKUP_DATABASE_URL" > "$tmp_dump"
  pg_dumpall --globals-only --no-role-passwords --dbname="$DAEP_BACKUP_DATABASE_URL" > "$tmp_globals"
  pg_restore --list "$tmp_dump" >/dev/null
else
  : "${DAEP_BACKUP_DB_PASSWORD:?Set DAEP_BACKUP_DB_PASSWORD for the dedicated backup role}"
  docker compose -f "$compose" exec -T postgres sh -ec '
    export PGPASSWORD="$DAEP_BACKUP_DB_PASSWORD"
    pg_dump -U daep_backup -d "$POSTGRES_DB" -Fc
  ' > "$tmp_dump"
  docker compose -f "$compose" exec -T postgres sh -ec '
    export PGPASSWORD="$DAEP_BACKUP_DB_PASSWORD"
    pg_dumpall -U daep_backup -d "$POSTGRES_DB" --globals-only --no-role-passwords
  ' > "$tmp_globals"
  docker compose -f "$compose" exec -T postgres pg_restore --list < "$tmp_dump" >/dev/null
fi

test -s "$tmp_dump"
test -s "$tmp_globals"
if grep -Eiq 'PASSWORD[[:space:]]+' "$tmp_globals"; then
  echo "Globals export unexpectedly contains role password clauses" >&2
  exit 2
fi
(cd "$tmpdir" && sha256sum "$(basename "$tmp_dump")" "$(basename "$tmp_globals")" > "$(basename "$tmp_checksum")")
chmod 600 "$tmp_dump" "$tmp_globals" "$tmp_checksum"

# Refuse same-second collisions rather than replacing an existing backup set.
for destination in "$file" "$globals" "$file.sha256"; do
  if [ -e "$destination" ]; then
    echo "Backup destination already exists: $destination" >&2
    exit 2
  fi
done

mv "$tmp_dump" "$file"
mv "$tmp_globals" "$globals"
mv "$tmp_checksum" "$file.sha256"
printf 'Backup created: %s\n' "$file"
printf 'Globals: %s\n' "$globals"
printf 'Checksum: %s\n' "$(cut -d ' ' -f 1 "$file.sha256")"
