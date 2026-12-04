#!/usr/bin/env bash
set -euo pipefail

repo_root=$(cd "$(dirname "$0")/.." && pwd)
tmpdir=$(mktemp -d)
trap 'rm -rf "$tmpdir"' EXIT
bin="$tmpdir/bin"
backup_dir="$tmpdir/backups"
mkdir -p "$bin" "$backup_dir"

cat > "$bin/date" <<'SH'
#!/bin/sh
printf '20261204T120000Z\n'
SH
cat > "$bin/pg_dump" <<'SH'
#!/bin/sh
printf 'valid-custom-dump\n'
SH
cat > "$bin/pg_dumpall" <<'SH'
#!/bin/sh
if [ "${FAIL_GLOBALS:-0}" = 1 ]; then
  printf 'partial globals\n'
  exit 1
fi
printf 'CREATE ROLE daep_backup;\n'
SH
cat > "$bin/pg_restore" <<'SH'
#!/bin/sh
exit 0
SH
chmod +x "$bin/"*

export PATH="$bin:$PATH"
export DAEP_BACKUP_DIR="$backup_dir"
export DAEP_BACKUP_DATABASE_URL="postgresql://daep_backup:fake@127.0.0.1:5432/daep"

# A failed globals export must clean all temporary files and publish nothing.
if FAIL_GLOBALS=1 bash "$repo_root/scripts/backup_postgres.sh"; then
  echo "backup unexpectedly succeeded after globals export failure" >&2
  exit 1
fi
if find "$backup_dir" -mindepth 1 -print -quit | grep -q .; then
  echo "failed backup left artifacts in the destination directory" >&2
  exit 1
fi

# A successful run publishes a complete, checksum-verifiable set.
bash "$repo_root/scripts/backup_postgres.sh"
dump="$backup_dir/daep-20261204T120000Z.dump"
globals="$backup_dir/daep-20261204T120000Z-globals.sql"
test -s "$dump"
test -s "$globals"
test -s "$dump.sha256"
(cd "$backup_dir" && sha256sum -c "$(basename "$dump").sha256")
test "$(stat -c '%a' "$dump")" = 600
test "$(stat -c '%a' "$globals")" = 600
test "$(stat -c '%a' "$dump.sha256")" = 600

# Same-second collisions must fail without replacing the published backup set.
before=$(sha256sum "$dump" "$globals" "$dump.sha256")
if bash "$repo_root/scripts/backup_postgres.sh"; then
  echo "backup unexpectedly overwrote an existing timestamped set" >&2
  exit 1
fi
after=$(sha256sum "$dump" "$globals" "$dump.sha256")
test "$before" = "$after"

if find "$backup_dir" -maxdepth 1 -name '.daep-backup.*' -print -quit | grep -q .; then
  echo "backup left a temporary staging directory" >&2
  exit 1
fi

echo "PASS: backup failure cleanup, atomic staging, checksum, permissions, and collision protection"
