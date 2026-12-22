#!/usr/bin/env bash
# CI only: seed each real parent schema with its own API, upgrade, then restore.
set -euo pipefail
export PGHOST=127.0.0.1 PGPORT=5432 PGUSER=postgres
root="$(git rev-parse --show-toplevel)"
tmp="$(mktemp -d)"
run_path() {
  local tag="$1" parent="$2" rev="$3" test="$4"
  shift 4
  local before="$tmp/${tag}_parent" db="daep_0088_${tag}" restore="daep_0089_${tag}_restore"
  local url="postgresql://postgres:postgres@127.0.0.1:5432"
  git -C "$root" worktree add --detach "$before" "$parent"
  createdb "$db"
  createdb "$restore"
  export DATABASE_URL="$url/$db" DAEP_PRIVILEGED_DATABASE_URL="$url/$db"
  (
    cd "$before"
    python -c "import app.main; app.main.bootstrap()"
    alembic upgrade head
    test "$(psql -Atqc 'SELECT version_num FROM alembic_version' "$db")" = "$rev"
    if [[ "$tag" == rework ]]; then
      # Extend the real historical HTTP fixture in this disposable checkout.
      cat >> "$test" <<'PY'

    replacement = call("POST", task_url + "/artifacts", {
        "artifact_type": "test_report",
        "uri": "https://example.invalid/rework-migration-a2",
        "metadata": {"test_summary": {"total": 1, "passed": 1, "failed": 0}},
        "manual_rework_id": a["id"],
    }, headers=developer)["artifact_version_id"]
    assert replacement != current.split("/")[4]
PY
    fi
    pytest -q "$test"
  )
  snapshot() {
    local dest="$1" table
    for table in "${tables[@]}"; do
      psql -X -Atq -v ON_ERROR_STOP=1 "$dest" -c "SELECT to_jsonb(t)::text FROM public.$table t ORDER BY to_jsonb(t)::text"
    done
  }
  local tables=("$@")
  # Require the primary business row, not just an empty database/tree.
  test "$(psql -Atqc "SELECT count(*) FROM public.${tables[0]}" "$db")" -gt 0
  if [[ "$tag" == rework ]]; then
    test "$(psql -Atqc "SELECT count(*) FROM artifact_manual_rework_deliveries d JOIN artifact_manual_reworks r ON (d.rework_id,d.tenant_id,d.project_id,d.task_id)=(r.id,r.tenant_id,r.project_id,r.task_id) WHERE d.replacement_version_id <> r.source_version_id" "$db")" -gt 0
  fi
  snapshot "$db" > "$tmp/$tag.before"
  (cd "$root"; alembic upgrade head)
  test "$(psql -Atqc 'SELECT version_num FROM alembic_version' "$db")" = '0089_110_acceptance_rework_merge'
  snapshot "$db" > "$tmp/$tag.after"
  cmp "$tmp/$tag.before" "$tmp/$tag.after"
  pg_dump -Fc -f "$tmp/$tag.dump" "$db"
  pg_restore --exit-on-error --dbname="$restore" "$tmp/$tag.dump"
  test "$(psql -Atqc 'SELECT version_num FROM alembic_version' "$restore")" = '0089_110_acceptance_rework_merge'
  snapshot "$restore" > "$tmp/$tag.restored"
  cmp "$tmp/$tag.before" "$tmp/$tag.restored"
  local table
  for table in acceptance_baselines acceptance_evidence_manifests acceptance_receipts artifact_manual_reworks artifact_manual_rework_deliveries; do
    test "$(psql -Atq "$restore" -c "SELECT relrowsecurity AND relforcerowsecurity AND has_table_privilege('daep_runtime', oid, 'SELECT') AND NOT has_table_privilege('daep_runtime', oid, 'UPDATE') FROM pg_class WHERE oid='public.$table'::regclass")" = 't'
  done
}
run_path acceptance c2b2277eb7d7ea5405a85cc244b742ef8622afd4 0088_110_acceptance_snapshots \
  tests/test_versioned_acceptance.py acceptance_receipts acceptance_baselines acceptance_evidence_manifests
run_path rework 72c9d1abb614b29c332ab70b37689514666167cb 0088_110_manual_artifact_rework \
  tests/test_manual_artifact_rework.py artifact_manual_reworks artifact_manual_rework_deliveries
