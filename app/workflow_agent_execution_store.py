"""Persistence primitives for guarded Workflow Agent execution records.

Only metadata and redacted outcome summaries are stored. This module does not
dispatch Agents, load credentials, or store prompts / artifact contents.
"""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta
from typing import Any

_TERMINAL = frozenset({"DRY_RUN", "FAILED", "CANCELLED"})


def ensure_workflow_agent_execution_schema(conn) -> None:
    """Create the legacy SQLite schema; PostgreSQL schema is managed by Alembic."""
    with conn() as c:
        # PostgreSQL is migration-only; do not perform opportunistic DDL at runtime.
        if hasattr(c, "c"):
            return
        c.execute("""
            CREATE TABLE IF NOT EXISTS workflow_workers (
                id TEXT PRIMARY KEY,
                tenant_id TEXT NOT NULL,
                project_id TEXT NOT NULL,
                name TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'ACTIVE' CHECK(status IN ('ACTIVE','DRAINING','OFFLINE','MAINTENANCE','REVOKED')),
                token_hash TEXT UNIQUE NOT NULL,
                capabilities_json TEXT NOT NULL DEFAULT '[]',
                max_concurrency INTEGER NOT NULL DEFAULT 5,
                created_by_member_id TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                last_seen_at TEXT,
                FOREIGN KEY(project_id) REFERENCES projects(id),
                FOREIGN KEY(created_by_member_id) REFERENCES members(id)
            )
        """)
        c.execute("""
            CREATE INDEX IF NOT EXISTS idx_workflow_workers_scope_status
            ON workflow_workers(tenant_id, project_id, status, created_at DESC)
        """)
        c.execute("""
            CREATE TABLE IF NOT EXISTS workflow_worker_heartbeat_samples (
                id TEXT PRIMARY KEY, worker_id TEXT NOT NULL, tenant_id TEXT NOT NULL,
                project_id TEXT NOT NULL, observed_at TEXT NOT NULL,
                active_executions INTEGER NOT NULL DEFAULT 0,
                worker_status TEXT NOT NULL, drained INTEGER NOT NULL DEFAULT 0,
                runtime_health TEXT NOT NULL DEFAULT 'UNKNOWN',
                FOREIGN KEY(worker_id) REFERENCES workflow_workers(id)
            )
        """)
        c.execute("""
            CREATE INDEX IF NOT EXISTS idx_workflow_worker_heartbeat_history
            ON workflow_worker_heartbeat_samples(tenant_id,project_id,worker_id,observed_at DESC)
        """)
        c.execute("""
            CREATE TABLE IF NOT EXISTS workflow_worker_events (
                id TEXT PRIMARY KEY, worker_id TEXT NOT NULL, tenant_id TEXT NOT NULL,
                project_id TEXT NOT NULL, actor_member_id TEXT NOT NULL,
                event_type TEXT NOT NULL, details_json TEXT NOT NULL DEFAULT '{}',
                created_at TEXT NOT NULL,
                FOREIGN KEY(worker_id) REFERENCES workflow_workers(id)
            )
        """)
        c.execute("""
            CREATE INDEX IF NOT EXISTS idx_workflow_worker_events_scope
            ON workflow_worker_events(tenant_id, project_id, worker_id, created_at DESC)
        """)
        c.execute("""
            CREATE TABLE IF NOT EXISTS workflow_agent_executions (
                id TEXT PRIMARY KEY,
                tenant_id TEXT NOT NULL,
                project_id TEXT NOT NULL,
                task_id TEXT NOT NULL,
                workflow_run_id TEXT NOT NULL,
                stage_key TEXT NOT NULL,
                profile_key TEXT NOT NULL,
                initiated_by_member_id TEXT NOT NULL,
                idempotency_key TEXT NOT NULL,
                status TEXT NOT NULL CHECK(status IN ('PLANNED','DRY_RUN','FAILED','CANCELLED')),
                timeout_seconds INTEGER NOT NULL,
                max_retries INTEGER NOT NULL,
                retry_delay_seconds INTEGER NOT NULL,
                result_json TEXT NOT NULL DEFAULT '{}',
                failure_code TEXT,
                failure_message TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                UNIQUE(tenant_id, idempotency_key)
            )
        """)
        c.execute("""
            CREATE INDEX IF NOT EXISTS idx_workflow_agent_executions_task
            ON workflow_agent_executions(tenant_id, project_id, task_id, created_at DESC)
        """)
        columns = {row["name"] for row in c.execute("PRAGMA table_info(workflow_agent_executions)").fetchall()}
        for name, definition in (
            ("worker_id", "TEXT"),
            ("lease_token", "TEXT"),
            ("lease_expires_at", "TEXT"),
            ("heartbeat_at", "TEXT"),
            ("attempt_count", "INTEGER NOT NULL DEFAULT 0"),
            ("worker_outcome", "TEXT"),
            ("worker_result_json", "TEXT NOT NULL DEFAULT '{}'"),
            ("worker_finished_at", "TEXT"),
            ("retry_of_execution_id", "TEXT"),
            ("superseded_by_execution_id", "TEXT"),
            ("available_at", "TEXT"),
            ("assigned_to_member_id", "TEXT"),
            ("assigned_by_member_id", "TEXT"),
            ("assigned_at", "TEXT"),
            ("intervention_status", "TEXT NOT NULL DEFAULT 'OPEN'"),
            ("intervention_acknowledged_at", "TEXT"),
            ("intervention_resolved_at", "TEXT"),
            ("intervention_resolution_note", "TEXT"),
            ("intervention_verification_evidence", "TEXT"),
            ("intervention_root_cause_category", "TEXT"),
            ("intervention_root_cause_note", "TEXT"),
            ("intervention_corrective_action", "TEXT"),
            ("intervention_feedback_stage_key", "TEXT"),
            ("dispatch_priority", "INTEGER NOT NULL DEFAULT 0"),
            ("dispatch_paused_at", "TEXT"),
            ("dispatch_paused_by", "TEXT"),
            ("dispatch_pause_reason", "TEXT"),
            ("worker_started_at", "TEXT"),
            ("lease_recovery_state", "TEXT NOT NULL DEFAULT 'NONE'"),
            ("lease_recovery_detected_at", "TEXT"),
            ("lease_recovery_resolved_at", "TEXT"),
            ("lease_recovery_resolved_by", "TEXT"),
            ("lease_recovery_note", "TEXT"),
        ):
            if name not in columns:
                c.execute(f"ALTER TABLE workflow_agent_executions ADD COLUMN {name} {definition}")
        c.execute("""
            CREATE INDEX IF NOT EXISTS idx_workflow_agent_executions_worker_lease
            ON workflow_agent_executions(status, lease_expires_at, created_at)
        """)
        c.execute("""
            CREATE TABLE IF NOT EXISTS workflow_agent_execution_artifacts (
                id TEXT PRIMARY KEY,
                tenant_id TEXT NOT NULL,
                execution_id TEXT NOT NULL,
                project_id TEXT NOT NULL,
                task_id TEXT NOT NULL,
                artifact_key TEXT NOT NULL,
                artifact_type TEXT NOT NULL,
                title TEXT NOT NULL,
                uri TEXT NOT NULL,
                commit_sha TEXT,
                metadata_json TEXT NOT NULL DEFAULT '{}',
                review_status TEXT NOT NULL DEFAULT 'PENDING',
                review_comment TEXT,
                reviewed_by_member_id TEXT,
                reviewed_at TEXT,
                created_at TEXT NOT NULL,
                UNIQUE(tenant_id, execution_id, artifact_key),
                FOREIGN KEY(execution_id) REFERENCES workflow_agent_executions(id)
            )
        """)
        c.execute("""
            CREATE INDEX IF NOT EXISTS idx_workflow_agent_execution_artifacts_task
            ON workflow_agent_execution_artifacts(tenant_id, task_id, created_at DESC)
        """)
        artifact_columns = {row["name"] for row in c.execute("PRAGMA table_info(workflow_agent_execution_artifacts)").fetchall()}
        for name, definition in (
            ("review_status", "TEXT NOT NULL DEFAULT 'PENDING'"),
            ("review_comment", "TEXT"),
            ("reviewed_by_member_id", "TEXT"),
            ("reviewed_at", "TEXT"),
        ):
            if name not in artifact_columns:
                c.execute(f"ALTER TABLE workflow_agent_execution_artifacts ADD COLUMN {name} {definition}")
        c.execute("""
            CREATE INDEX IF NOT EXISTS idx_workflow_agent_execution_artifacts_review
            ON workflow_agent_execution_artifacts(tenant_id, project_id, review_status, created_at DESC)
        """)
        c.execute("""
            CREATE TABLE IF NOT EXISTS workflow_agent_execution_worker_events (
                id TEXT PRIMARY KEY,
                execution_id TEXT NOT NULL,
                tenant_id TEXT NOT NULL,
                worker_id TEXT NOT NULL,
                event_type TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                created_at TEXT NOT NULL,
                FOREIGN KEY(execution_id) REFERENCES workflow_agent_executions(id)
            )
        """)
        c.execute("""
            CREATE INDEX IF NOT EXISTS idx_workflow_agent_worker_events_execution
            ON workflow_agent_execution_worker_events(tenant_id, execution_id, created_at)
        """)
        c.execute("""
            CREATE TABLE IF NOT EXISTS workflow_agent_execution_events (
                id TEXT PRIMARY KEY,
                execution_id TEXT NOT NULL,
                tenant_id TEXT NOT NULL,
                event_type TEXT NOT NULL,
                actor_member_id TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                created_at TEXT NOT NULL,
                FOREIGN KEY(execution_id) REFERENCES workflow_agent_executions(id)
            )
        """)
        c.execute("""
            CREATE INDEX IF NOT EXISTS idx_workflow_agent_execution_events_run
            ON workflow_agent_execution_events(tenant_id, execution_id, created_at)
        """)
        c.execute("""
            CREATE TABLE IF NOT EXISTS workflow_sdlc_feedback_items (
                id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL, project_id TEXT NOT NULL,
                requirement_id TEXT NOT NULL, task_id TEXT NOT NULL, workflow_run_id TEXT NOT NULL,
                execution_id TEXT NOT NULL UNIQUE, feedback_stage_key TEXT NOT NULL,
                root_cause_category TEXT NOT NULL, root_cause_note TEXT NOT NULL,
                corrective_action TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'OPEN' CHECK(status IN ('OPEN','IN_PROGRESS','DONE')),
                assigned_to_member_id TEXT, created_by_member_id TEXT NOT NULL,
                created_at TEXT NOT NULL, updated_at TEXT NOT NULL, completed_at TEXT
            )
        """)
        c.execute("""
            CREATE INDEX IF NOT EXISTS idx_workflow_sdlc_feedback_project
            ON workflow_sdlc_feedback_items(tenant_id, project_id, status, created_at DESC)
        """)
        feedback_columns = {row["name"] for row in c.execute("PRAGMA table_info(workflow_sdlc_feedback_items)").fetchall()}
        for name, definition in (
            ("tapd_sync_status", "TEXT NOT NULL DEFAULT 'NOT_CONFIGURED'"),
            ("tapd_bug_id", "TEXT"),
            ("tapd_bug_url", "TEXT"),
            ("tapd_attempts", "INTEGER NOT NULL DEFAULT 0"),
            ("tapd_next_attempt_at", "TEXT"),
            ("tapd_last_error", "TEXT"),
            ("tapd_synced_at", "TEXT"),
        ):
            if name not in feedback_columns:
                c.execute(f"ALTER TABLE workflow_sdlc_feedback_items ADD COLUMN {name} {definition}")
        c.execute("""
            CREATE INDEX IF NOT EXISTS idx_workflow_sdlc_feedback_tapd_dispatch
            ON workflow_sdlc_feedback_items(tapd_sync_status, tapd_next_attempt_at, created_at)
        """)


def _event(c, execution_id: str, tenant_id: str, event_type: str,
           actor_member_id: str, payload: dict[str, Any], timestamp: str) -> None:
    c.execute(
        """INSERT INTO workflow_agent_execution_events
           (id,execution_id,tenant_id,event_type,actor_member_id,payload_json,created_at)
           VALUES(?,?,?,?,?,?,?)""",
        (f"wfaevt_{uuid.uuid4().hex}", execution_id, tenant_id, event_type,
         actor_member_id, json.dumps(payload, sort_keys=True, separators=(",", ":")), timestamp),
    )


def create_or_get_execution(c, plan, timestamp: str) -> tuple[dict[str, Any], bool]:
    """Atomically create one PLANNED record per tenant/idempotency key."""
    execution_id = f"wfaexec_{uuid.uuid4().hex}"
    insert_cursor = c.execute(
        """INSERT INTO workflow_agent_executions
           (id,tenant_id,project_id,task_id,workflow_run_id,stage_key,profile_key,
            initiated_by_member_id,idempotency_key,status,timeout_seconds,max_retries,
            retry_delay_seconds,result_json,created_at,updated_at)
           VALUES(?,?,?,?,?,?,?,?,?,'PLANNED',?,?,?,'{}',?,?)
           ON CONFLICT (tenant_id, idempotency_key) DO NOTHING""",
        (execution_id, plan.tenant_id, plan.project_id, plan.task_id,
         plan.workflow_run_id, plan.stage_key, plan.profile_key,
         plan.initiated_by_member_id, plan.idempotency_key, plan.timeout_seconds,
         plan.max_retries, plan.retry_delay_seconds, timestamp, timestamp),
    )
    created = insert_cursor.rowcount == 1
    row = c.execute(
        """SELECT * FROM workflow_agent_executions
           WHERE tenant_id=? AND idempotency_key=?""",
        (plan.tenant_id, plan.idempotency_key),
    ).fetchone()
    if not row:
        raise RuntimeError("execution record could not be loaded after insert")
    if created:
        _event(c, row["id"], plan.tenant_id, "workflow.agent_execution.planned",
               plan.initiated_by_member_id,
               {"project_id": plan.project_id, "task_id": plan.task_id,
                "workflow_run_id": plan.workflow_run_id, "stage_key": plan.stage_key,
                "profile_key": plan.profile_key, "status": "PLANNED"}, timestamp)
    return dict(row), created


def complete_dry_run(c, *, tenant_id: str, execution_id: str,
                     actor_member_id: str, timestamp: str,
                     result: dict[str, Any]) -> dict[str, Any]:
    """Move a planned record to DRY_RUN once; terminal records are immutable."""
    safe_result = {
        key: result[key] for key in (
            "message", "timeout_seconds", "max_retries", "retry_delay_seconds"
        ) if key in result
    }
    encoded = json.dumps(safe_result, sort_keys=True, separators=(",", ":"))
    update_cursor = c.execute(
        """UPDATE workflow_agent_executions
           SET status='DRY_RUN',result_json=?,updated_at=?
           WHERE tenant_id=? AND id=? AND status='PLANNED'""",
        (encoded, timestamp, tenant_id, execution_id),
    )
    changed = update_cursor.rowcount
    if changed:
        _event(c, execution_id, tenant_id, "workflow.agent_execution.dry_run",
               actor_member_id, {"status": "DRY_RUN", "result": safe_result}, timestamp)
    row = c.execute(
        "SELECT * FROM workflow_agent_executions WHERE tenant_id=? AND id=?",
        (tenant_id, execution_id),
    ).fetchone()
    if not row:
        raise LookupError("execution record not found")
    return dict(row)


def _worker_event(c, execution_id: str, tenant_id: str, worker_id: str,
                  event_type: str, payload: dict[str, Any], timestamp: str) -> None:
    c.execute(
        """INSERT INTO workflow_agent_execution_worker_events
           (id,execution_id,tenant_id,worker_id,event_type,payload_json,created_at)
           VALUES(?,?,?,?,?,?,?)""",
        (f"wfaw_evt_{uuid.uuid4().hex}", execution_id, tenant_id, worker_id,
         event_type, json.dumps(payload, sort_keys=True, separators=(",", ":")), timestamp),
    )


def lock_worker_claim_capacity(c, *, worker_id: str, timestamp: str) -> int:
    """Serialize claims for one Worker and return its currently live lease count."""
    if hasattr(c, "in_transaction"):
        # Production SQLite connections are fresh per request. BEGIN IMMEDIATE
        # prevents two Workers from racing the same task/capacity snapshot.
        if not c.in_transaction:
            c.execute("BEGIN IMMEDIATE")
    else:
        # PostgreSQL advisory transaction locks serialize concurrent claim
        # requests for the same logical Worker without a schema-side lock row.
        c.execute(
            "SELECT pg_advisory_xact_lock(hashtext(?))",
            (f"daep-worker-claim:{worker_id}",),
        )
    row = c.execute(
        """SELECT COUNT(*) AS active_count
           FROM workflow_agent_executions
           WHERE worker_id=? AND status='PLANNED' AND worker_outcome IS NULL
             AND lease_expires_at>?""",
        (worker_id, timestamp),
    ).fetchone()
    return int(row["active_count"] if isinstance(row, dict) or hasattr(row, "keys") else row[0])


def claim_execution_leases(c, *, worker_id: str, limit: int, lease_seconds: int,
                            timestamp: str, lease_expires_at: str, project_id: str | None = None,
                            tenant_id: str | None = None) -> list[dict[str, Any]]:
    """Atomically lease available PLANNED executions; never dispatch an Agent."""
    # Lease expiry is not proof that the external Runtime has stopped.
    # Quarantine expired leases and require explicit human confirmation.
    expired_rows = c.execute(
        """SELECT id,tenant_id,worker_id,attempt_count,max_retries
           FROM workflow_agent_executions
           WHERE status='PLANNED' AND worker_outcome IS NULL
             AND lease_expires_at IS NOT NULL
             AND lease_expires_at<=? AND lease_recovery_state='NONE'
             AND (? IS NULL OR (tenant_id=? AND worker_id=?))""",
        (timestamp, tenant_id, tenant_id, worker_id),
    ).fetchall()
    for item in expired_rows:
        changed = c.execute(
            """UPDATE workflow_agent_executions
               SET lease_recovery_state='REQUIRED',lease_recovery_detected_at=?,updated_at=?
               WHERE id=? AND tenant_id=? AND status='PLANNED'
                 AND worker_id=? AND lease_expires_at<=? AND lease_recovery_state='NONE'""",
            (timestamp, timestamp, item["id"], item["tenant_id"], item["worker_id"], timestamp),
        )
        if changed.rowcount == 1:
            _worker_event(
                c, item["id"], item["tenant_id"], item["worker_id"],
                "workflow.agent_execution.lease_recovery_required",
                {"attempt_count": item["attempt_count"], "max_retries": item["max_retries"],
                 "warning": "Lease expiry does not prove the external Runtime has stopped"},
                timestamp,
            )

    rows = c.execute(
        """SELECT id,tenant_id,task_id FROM workflow_agent_executions
           WHERE status='PLANNED' AND worker_outcome IS NULL AND attempt_count<=max_retries
             AND worker_id IS NULL AND lease_token IS NULL AND lease_expires_at IS NULL
             AND (available_at IS NULL OR available_at<=?)
             AND (lease_expires_at IS NULL OR lease_expires_at<=?)
             AND dispatch_paused_at IS NULL
             AND (? IS NULL OR tenant_id=?) AND (? IS NULL OR project_id=?)
           ORDER BY dispatch_priority DESC,created_at,id LIMIT ?""",
        (timestamp, timestamp, tenant_id, tenant_id, project_id, project_id, limit),
    ).fetchall()
    claimed = []
    for candidate in rows:
        if not hasattr(c, "in_transaction"):
            c.execute(
                "SELECT pg_advisory_xact_lock(hashtext(?))",
                (f"daep-task-dispatch:{candidate['tenant_id']}:{candidate['task_id']}",),
            )
        active_sibling = c.execute(
            """SELECT id FROM workflow_agent_executions
               WHERE tenant_id=? AND task_id=? AND id<>?
                 AND status='PLANNED' AND worker_outcome IS NULL
                 AND worker_id IS NOT NULL AND lease_expires_at>?
               LIMIT 1""",
            (candidate["tenant_id"], candidate["task_id"], candidate["id"], timestamp),
        ).fetchone()
        if active_sibling:
            continue
        token = uuid.uuid4().hex
        updated = c.execute(
            """UPDATE workflow_agent_executions
               SET worker_id=?,lease_token=?,lease_expires_at=?,heartbeat_at=?,worker_started_at=?,
                   available_at=NULL,attempt_count=attempt_count+1,updated_at=?
               WHERE id=? AND tenant_id=? AND status='PLANNED'
                 AND worker_outcome IS NULL
                 AND (lease_expires_at IS NULL OR lease_expires_at<=?)
                 AND dispatch_paused_at IS NULL
                 AND NOT EXISTS (
                     SELECT 1 FROM workflow_agent_executions sibling
                     WHERE sibling.tenant_id=workflow_agent_executions.tenant_id
                       AND sibling.task_id=workflow_agent_executions.task_id
                       AND sibling.id<>workflow_agent_executions.id
                       AND sibling.status='PLANNED' AND sibling.worker_outcome IS NULL
                       AND sibling.worker_id IS NOT NULL AND sibling.lease_expires_at>?
                 )""",
            (worker_id, token, lease_expires_at, timestamp, timestamp, timestamp,
             candidate["id"], candidate["tenant_id"], timestamp, timestamp),
        )
        if updated.rowcount != 1:
            continue
        row = c.execute(
            """SELECT id,tenant_id,project_id,task_id,workflow_run_id,stage_key,
                      profile_key,status,timeout_seconds,max_retries,retry_delay_seconds,
                      attempt_count,worker_id,lease_token,lease_expires_at,heartbeat_at,created_at,updated_at
               FROM workflow_agent_executions WHERE id=? AND tenant_id=?""",
            (candidate["id"], candidate["tenant_id"]),
        ).fetchone()
        _worker_event(c, row["id"], row["tenant_id"], worker_id,
                      "workflow.agent_execution.lease_claimed",
                      {"attempt_count": row["attempt_count"], "lease_expires_at": lease_expires_at},
                      timestamp)
        claimed.append(dict(row))
    return claimed


def heartbeat_execution_lease(c, *, tenant_id: str, execution_id: str,
                              worker_id: str, lease_token: str, timestamp: str,
                              lease_expires_at: str) -> dict[str, Any] | None:
    """Renew only a live lease owned by the presenting Worker."""
    updated = c.execute(
        """UPDATE workflow_agent_executions
           SET heartbeat_at=?,lease_expires_at=?,updated_at=?
           WHERE tenant_id=? AND id=? AND status='PLANNED' AND worker_outcome IS NULL
             AND worker_id=? AND lease_token=? AND lease_expires_at>?""",
        (timestamp, lease_expires_at, timestamp, tenant_id, execution_id,
         worker_id, lease_token, timestamp),
    )
    if updated.rowcount != 1:
        return None
    row = c.execute(
        """SELECT id,tenant_id,project_id,task_id,workflow_run_id,status,
                  worker_id,lease_expires_at,heartbeat_at,attempt_count,updated_at
           FROM workflow_agent_executions WHERE tenant_id=? AND id=?""",
        (tenant_id, execution_id),
    ).fetchone()
    _worker_event(c, execution_id, tenant_id, worker_id,
                  "workflow.agent_execution.heartbeat",
                  {"lease_expires_at": lease_expires_at}, timestamp)
    return dict(row)



def report_execution_result(c, *, tenant_id: str, execution_id: str,
                            worker_id: str, lease_token: str, outcome: str,
                            summary: str, timestamp: str,
                            artifacts: list[dict[str, Any]] | None = None) -> dict[str, Any] | None:
    """Accept one terminal Worker report and its artifacts under the same live lease."""
    if outcome not in ("SUCCEEDED", "FAILED"):
        raise ValueError("unsupported Worker outcome")
    artifacts = artifacts or []
    owner = c.execute(
        """SELECT project_id,task_id FROM workflow_agent_executions
           WHERE tenant_id=? AND id=? AND status='PLANNED' AND worker_outcome IS NULL
             AND worker_id=? AND lease_token=? AND lease_expires_at>?""",
        (tenant_id, execution_id, worker_id, lease_token, timestamp),
    ).fetchone()
    if not owner:
        return None
    safe_result = {"summary": summary, "artifact_count": len(artifacts)}
    encoded = json.dumps(safe_result, sort_keys=True, separators=(",", ":"))
    failure_code = "WORKER_REPORTED_FAILURE" if outcome == "FAILED" else None
    updated = c.execute(
        """UPDATE workflow_agent_executions
           SET worker_outcome=?,worker_result_json=?,worker_finished_at=?,
               lease_token=NULL,lease_expires_at=NULL,heartbeat_at=?,updated_at=?,
               status=CASE WHEN ?='FAILED' THEN 'FAILED' ELSE status END,
               failure_code=CASE WHEN ?='FAILED' THEN ? ELSE failure_code END,
               failure_message=CASE WHEN ?='FAILED' THEN ? ELSE failure_message END
           WHERE tenant_id=? AND id=? AND status='PLANNED'
             AND worker_outcome IS NULL AND worker_id=? AND lease_token=?
             AND lease_expires_at>?""",
        (outcome, encoded, timestamp, timestamp, timestamp,
         outcome, outcome, failure_code, outcome, summary,
         tenant_id, execution_id, worker_id, lease_token, timestamp),
    )
    if updated.rowcount != 1:
        return None
    for artifact in artifacts:
        artifact_id = f"wfaart_{uuid.uuid4().hex}"
        c.execute(
            """INSERT INTO workflow_agent_execution_artifacts
               (id,tenant_id,execution_id,project_id,task_id,artifact_key,artifact_type,
                title,uri,commit_sha,metadata_json,created_at)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
            (artifact_id, tenant_id, execution_id,
             owner["project_id"], owner["task_id"], artifact["artifact_key"],
             artifact["artifact_type"], artifact["title"], artifact["uri"],
             artifact.get("commit_sha"),
             json.dumps(artifact.get("metadata") or {}, sort_keys=True, separators=(",", ":")),
             timestamp),
        )
        _worker_event(
            c, execution_id, tenant_id, worker_id,
            "workflow.agent_execution.artifact_submitted",
            {
                "artifact_id": artifact_id,
                "artifact_key": artifact["artifact_key"],
                "artifact_type": artifact["artifact_type"],
                "title": artifact["title"],
                "commit_sha": artifact.get("commit_sha"),
            },
            timestamp,
        )
    _worker_event(
        c, execution_id, tenant_id, worker_id,
        "workflow.agent_execution.result_reported",
        {"outcome": outcome, "summary": summary, "finished_at": timestamp},
        timestamp,
    )
    retry_execution = None
    if outcome == "FAILED":
        source = c.execute(
            """SELECT * FROM workflow_agent_executions
               WHERE tenant_id=? AND id=?""",
            (tenant_id, execution_id),
        ).fetchone()
        # Automatic retries are reserved for pure Worker failures in the
        # currently active stage. A submitted artifact must go through human review.
        active_stage = c.execute(
            """SELECT current_stage_key FROM workflow_runs
               WHERE tenant_id=? AND project_id=? AND task_id=? AND id=? AND status='ACTIVE'""",
            (tenant_id, source["project_id"], source["task_id"], source["workflow_run_id"]),
        ).fetchone() if source else None
        submitted_artifact = c.execute(
            """SELECT 1 FROM workflow_agent_execution_artifacts
               WHERE tenant_id=? AND execution_id=? LIMIT 1""",
            (tenant_id, execution_id),
        ).fetchone()
        if (source and active_stage
                and str(active_stage["current_stage_key"] or "").upper() == str(source["stage_key"] or "").upper()
                and not submitted_artifact
                and int(source["attempt_count"] or 0) <= int(source["max_retries"] or 0)):
            retry_id = "wfaexec_" + uuid.uuid4().hex
            retry_key = "failure-retry:" + execution_id
            available_at = (
                datetime.fromisoformat(timestamp)
                + timedelta(seconds=int(source["retry_delay_seconds"] or 0))
            ).isoformat()
            inserted = c.execute(
                """INSERT INTO workflow_agent_executions
                   (id,tenant_id,project_id,task_id,workflow_run_id,stage_key,profile_key,
                    initiated_by_member_id,idempotency_key,status,timeout_seconds,max_retries,
                    retry_delay_seconds,result_json,attempt_count,retry_of_execution_id,
                    available_at,created_at,updated_at)
                   VALUES(?,?,?,?,?,?,?,?,?,'PLANNED',?,?,?,'{}',?,?,?,?,?)
                   ON CONFLICT (tenant_id, idempotency_key) DO NOTHING""",
                (retry_id,tenant_id,source["project_id"],source["task_id"],
                 source["workflow_run_id"],source["stage_key"],source["profile_key"],
                 source["initiated_by_member_id"],retry_key,source["timeout_seconds"],
                 source["max_retries"],source["retry_delay_seconds"],source["attempt_count"],
                 execution_id,available_at,timestamp,timestamp),
            )
            retry_row = c.execute(
                """SELECT * FROM workflow_agent_executions
                   WHERE tenant_id=? AND idempotency_key=?""",
                (tenant_id,retry_key),
            ).fetchone()
            if retry_row:
                c.execute(
                    """UPDATE workflow_agent_executions
                       SET superseded_by_execution_id=?,updated_at=?
                       WHERE tenant_id=? AND id=? AND superseded_by_execution_id IS NULL""",
                    (retry_row["id"],timestamp,tenant_id,execution_id),
                )
                retry_execution = {
                    "id": retry_row["id"],
                    "available_at": retry_row["available_at"],
                    "created": inserted.rowcount == 1,
                }
                if inserted.rowcount == 1:
                    _event(
                        c,retry_row["id"],tenant_id,
                        "workflow.agent_execution.failure_retry_scheduled",
                        source["initiated_by_member_id"],
                        {"retry_of_execution_id":execution_id,
                         "attempt_count":source["attempt_count"],
                         "max_retries":source["max_retries"],
                         "available_at":available_at},
                        timestamp,
                    )
                    _worker_event(
                        c,execution_id,tenant_id,worker_id,
                        "workflow.agent_execution.retry_scheduled",
                        {"retry_execution_id":retry_row["id"],
                         "available_at":available_at,
                         "attempt_count":source["attempt_count"],
                         "max_retries":source["max_retries"]},
                        timestamp,
                    )
    row = c.execute(
        """SELECT id,tenant_id,status,worker_outcome,worker_result_json,
                  worker_finished_at,worker_id,attempt_count,updated_at
           FROM workflow_agent_executions WHERE tenant_id=? AND id=?""",
        (tenant_id, execution_id),
    ).fetchone()
    result = dict(row)
    result["worker_result"] = json.loads(result.pop("worker_result_json") or "{}")
    result["retry_execution"] = retry_execution
    return result

def _retry_artifact_lineage(c, *, tenant_id: str, project_id: str,
                           execution_id: str, max_depth: int = 50) -> list[dict[str, Any]]:
    """Return immutable rejected-artifact snapshots from root execution to parent."""
    chain = []
    seen = set()
    current_id = execution_id
    depth = 0
    while current_id and current_id not in seen and depth < max_depth:
        seen.add(current_id)
        execution = c.execute(
            """SELECT id,retry_of_execution_id FROM workflow_agent_executions
               WHERE tenant_id=? AND project_id=? AND id=?""",
            (tenant_id, project_id, current_id),
        ).fetchone()
        if not execution:
            break
        artifacts = c.execute(
            """SELECT id,artifact_key,artifact_type,title,review_comment,
                      reviewed_by_member_id,reviewed_at
               FROM workflow_agent_execution_artifacts
               WHERE tenant_id=? AND execution_id=? AND review_status='REJECTED'
               ORDER BY created_at,id""",
            (tenant_id, current_id),
        ).fetchall()
        chain.append({
            "execution_id": current_id,
            "source_artifacts": [{
                "artifact_id": item["id"], "artifact_key": item["artifact_key"],
                "artifact_type": item["artifact_type"], "title": item["title"],
                "review_comment": item["review_comment"] or "",
                "reviewed_by_member_id": item["reviewed_by_member_id"],
                "reviewed_at": item["reviewed_at"],
            } for item in artifacts],
        })
        current_id = execution["retry_of_execution_id"]
        depth += 1
    chain.reverse()
    return chain


def create_retry_execution(c, *, tenant_id: str, project_id: str,
                           execution_id: str, actor_member_id: str,
                           reason: str, timestamp: str,
                           target_stage_key: str | None = None,
                           profile_key: str | None = None,
                           timeout_seconds: int | None = None,
                           max_retries: int | None = None,
                           retry_delay_seconds: int | None = None) -> dict[str, Any] | None:
    """Create a fresh execution for a rejected attempt, optionally at a Workflow-selected rework stage."""
    source = c.execute(
        """SELECT * FROM workflow_agent_executions
           WHERE tenant_id=? AND project_id=? AND id=?""",
        (tenant_id, project_id, execution_id),
    ).fetchone()
    if not source or source["superseded_by_execution_id"]:
        return None
    rejected = c.execute(
        """SELECT id,artifact_key,artifact_type,title,review_comment,
                  reviewed_by_member_id,reviewed_at
           FROM workflow_agent_execution_artifacts
           WHERE tenant_id=? AND execution_id=? AND review_status='REJECTED'
           ORDER BY created_at,id""",
        (tenant_id, execution_id),
    ).fetchall()
    source_artifacts = [
        {
            "artifact_id": item["id"],
            "artifact_key": item["artifact_key"],
            "artifact_type": item["artifact_type"],
            "title": item["title"],
            "review_comment": item["review_comment"] or "",
            "reviewed_by_member_id": item["reviewed_by_member_id"],
            "reviewed_at": item["reviewed_at"],
        }
        for item in rejected
    ]
    lineage_chain = _retry_artifact_lineage(
        c, tenant_id=tenant_id, project_id=project_id,
        execution_id=execution_id,
    )
    # A Worker failure alone is not a rework decision. A manager may manually
    # retry a pure failure only after the configured automatic retry budget is
    # exhausted; submitted Artifacts instead require an explicit human rejection.
    is_worker_failure_retry = (
        source["worker_outcome"] == "FAILED"
        and not rejected
        and int(source["attempt_count"] or 0) > int(source["max_retries"] or 0)
    )
    # An explicit human rejection authorizes rework even when the Worker
    # reported a partial failure after submitting reviewable output.
    is_artifact_rework = source["worker_outcome"] in ("SUCCEEDED", "FAILED") and bool(rejected)
    if not (is_worker_failure_retry or is_artifact_rework):
        return None
    active_run = c.execute(
        """SELECT current_stage_key FROM workflow_runs
           WHERE tenant_id=? AND project_id=? AND task_id=? AND id=? AND status='ACTIVE'""",
        (tenant_id, project_id, source["task_id"], source["workflow_run_id"]),
    ).fetchone()
    target_stage = str(target_stage_key or source["stage_key"] or "").strip().upper()
    if (not active_run or not target_stage or
            str(active_run["current_stage_key"] or "").upper() != target_stage):
        return None
    if target_stage != str(source["stage_key"] or "").upper() and not is_artifact_rework:
        return None
    target_profile = str(profile_key or source["profile_key"] or "").strip()
    target_timeout = int(timeout_seconds if timeout_seconds is not None else source["timeout_seconds"])
    target_max_retries = int(max_retries if max_retries is not None else source["max_retries"])
    target_retry_delay = int(retry_delay_seconds if retry_delay_seconds is not None else source["retry_delay_seconds"])
    if (not target_profile or not 30 <= target_timeout <= 86400
            or not 0 <= target_max_retries <= 10
            or not 0 <= target_retry_delay <= 3600):
        return None

    retry_id = "wfaexec_" + uuid.uuid4().hex
    idempotency_key = "retry:" + execution_id + ":" + uuid.uuid4().hex
    updated = c.execute(
        """UPDATE workflow_agent_executions
           SET superseded_by_execution_id=?,updated_at=?
           WHERE tenant_id=? AND project_id=? AND id=? AND superseded_by_execution_id IS NULL""",
        (retry_id, timestamp, tenant_id, project_id, execution_id),
    )
    if updated.rowcount != 1:
        return None
    c.execute(
        """INSERT INTO workflow_agent_executions
           (id,tenant_id,project_id,task_id,workflow_run_id,stage_key,profile_key,
            initiated_by_member_id,idempotency_key,status,timeout_seconds,max_retries,
            retry_delay_seconds,result_json,retry_of_execution_id,created_at,updated_at)
           VALUES(?,?,?,?,?,?,?,?,?,'PLANNED',?,?,?,'{}',?,?,?)""",
        (retry_id, tenant_id, project_id, source["task_id"], source["workflow_run_id"],
         target_stage, target_profile, actor_member_id, idempotency_key,
         target_timeout, target_max_retries, target_retry_delay,
         execution_id, timestamp, timestamp),
    )
    _event(c, execution_id, tenant_id, "workflow.agent_execution.retry_requested",
           actor_member_id,
           {"retry_execution_id": retry_id, "source_stage_key": source["stage_key"],
            "target_stage_key": target_stage, "reason": reason,
            "rejected_artifact_ids": [item["id"] for item in rejected],
            "source_artifacts": source_artifacts, "lineage_chain": lineage_chain}, timestamp)
    _event(c, retry_id, tenant_id, "workflow.agent_execution.retry_created",
           actor_member_id,
           {"retry_of_execution_id": execution_id, "source_stage_key": source["stage_key"],
            "stage_key": target_stage, "reason": reason,
            "rejected_artifact_ids": [item["id"] for item in rejected],
            "source_artifacts": source_artifacts, "lineage_chain": lineage_chain}, timestamp)
    row = c.execute(
        "SELECT * FROM workflow_agent_executions WHERE tenant_id=? AND id=?",
        (tenant_id, retry_id),
    ).fetchone()
    result = dict(row)
    result["source_artifacts"] = source_artifacts
    result["lineage_chain"] = lineage_chain
    return result


def task_execution_acceptance_blockers(c, *, tenant_id: str, project_id: str,
                                       task_id: str) -> list[dict[str, Any]]:
    """Return current-Run Agent executions that are not fully human-accepted.

    Historical executions from closed Runs do not block a reopened Task. Tasks
    without an active tracked Run or without Agent executions keep legacy behavior.
    """
    run = c.execute(
        """SELECT id FROM workflow_runs
           WHERE tenant_id=? AND project_id=? AND task_id=? AND status='ACTIVE'
           ORDER BY started_at DESC,id DESC LIMIT 1""",
        (tenant_id, project_id, task_id),
    ).fetchone()
    if not run:
        return []
    executions = c.execute(
        """SELECT id,stage_key,status,worker_outcome
           FROM workflow_agent_executions
           WHERE tenant_id=? AND project_id=? AND task_id=? AND workflow_run_id=?
             AND superseded_by_execution_id IS NULL
           ORDER BY created_at,id""",
        (tenant_id, project_id, task_id, run["id"]),
    ).fetchall()
    blockers = []
    for execution in executions:
        artifacts = c.execute(
            """SELECT id,artifact_key,review_status
               FROM workflow_agent_execution_artifacts
               WHERE tenant_id=? AND execution_id=? ORDER BY created_at,id""",
            (tenant_id, execution["id"]),
        ).fetchall()
        reasons = []
        if execution["worker_outcome"] != "SUCCEEDED":
            reasons.append("WORKER_NOT_SUCCEEDED")
        if not artifacts:
            reasons.append("NO_ARTIFACTS")
        pending = [item["id"] for item in artifacts if item["review_status"] == "PENDING"]
        rejected = [item["id"] for item in artifacts if item["review_status"] == "REJECTED"]
        unknown_review = [
            item["id"] for item in artifacts
            if item["review_status"] not in ("PENDING", "APPROVED", "REJECTED")
        ]
        if pending:
            reasons.append("ARTIFACTS_PENDING_REVIEW")
        if rejected:
            reasons.append("ARTIFACTS_REJECTED")
        if unknown_review:
            reasons.append("ARTIFACT_REVIEW_STATUS_UNKNOWN")
        if reasons:
            blockers.append({
                "execution_id": execution["id"],
                "stage_key": execution["stage_key"],
                "worker_outcome": execution["worker_outcome"],
                "reasons": reasons,
                "pending_artifact_ids": pending,
                "rejected_artifact_ids": rejected,
                "unknown_review_artifact_ids": unknown_review,
            })
    return blockers


def list_execution_artifacts(c, *, tenant_id: str, execution_id: str) -> list[dict[str, Any]]:
    rows = c.execute(
        """SELECT id,artifact_key,artifact_type,title,uri,commit_sha,metadata_json,
                  review_status,review_comment,reviewed_by_member_id,reviewed_at,created_at
           FROM workflow_agent_execution_artifacts
           WHERE tenant_id=? AND execution_id=? ORDER BY created_at,id""",
        (tenant_id, execution_id),
    ).fetchall()
    items = []
    for row in rows:
        item = dict(row)
        item["metadata"] = json.loads(item.pop("metadata_json") or "{}")
        items.append(item)
    return items


def get_execution(c, *, tenant_id: str, execution_id: str) -> dict[str, Any] | None:
    row = c.execute(
        "SELECT * FROM workflow_agent_executions WHERE tenant_id=? AND id=?",
        (tenant_id, execution_id),
    ).fetchone()
    if not row:
        return None
    record = dict(row)
    record["result"] = json.loads(record.pop("result_json") or "{}")
    record.pop("failure_message", None)
    return record


def list_execution_events(c, *, tenant_id: str, execution_id: str) -> list[dict[str, Any]]:
    rows = c.execute(
        """SELECT event_type,actor_member_id,payload_json,created_at
           FROM workflow_agent_execution_events
           WHERE tenant_id=? AND execution_id=? ORDER BY created_at,id""",
        (tenant_id, execution_id),
    ).fetchall()
    return [{**dict(row), "payload": json.loads(row["payload_json"])} for row in rows]


def create_or_get_orchestrated_execution(
    c, *, tenant_id: str, project_id: str, task_id: str, workflow_run_id: str,
    stage_key: str, profile_key: str, initiated_by_member_id: str,
    timeout_seconds: int, max_retries: int, retry_delay_seconds: int,
    timestamp: str,
) -> tuple[dict[str, Any], bool]:
    """Idempotently plan the Agent execution for one Workflow Run stage."""
    import re
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,99}", profile_key or ""):
        raise ValueError("AGENT node requires a valid agent_profile_key")
    if not (30 <= timeout_seconds <= 86400 and 0 <= max_retries <= 10
            and 0 <= retry_delay_seconds <= 3600):
        raise ValueError("Agent execution policy is outside supported bounds")
    idempotency_key = f"orchestrator:{workflow_run_id}:{stage_key}"
    plan_id = "wfaexec_" + uuid.uuid4().hex
    cursor = c.execute(
        """INSERT INTO workflow_agent_executions
           (id,tenant_id,project_id,task_id,workflow_run_id,stage_key,profile_key,
            initiated_by_member_id,idempotency_key,status,timeout_seconds,max_retries,
            retry_delay_seconds,result_json,created_at,updated_at)
           VALUES(?,?,?,?,?,?,?,?,?,'PLANNED',?,?,?,'{}',?,?)
           ON CONFLICT (tenant_id, idempotency_key) DO NOTHING""",
        (plan_id,tenant_id,project_id,task_id,workflow_run_id,stage_key,profile_key,
         initiated_by_member_id,idempotency_key,timeout_seconds,max_retries,
         retry_delay_seconds,timestamp,timestamp),
    )
    created = cursor.rowcount == 1
    row = c.execute(
        "SELECT * FROM workflow_agent_executions WHERE tenant_id=? AND idempotency_key=?",
        (tenant_id,idempotency_key),
    ).fetchone()
    if not row:
        raise RuntimeError("orchestrated Agent execution could not be loaded")
    if created:
        _event(c,row["id"],tenant_id,"workflow.agent_execution.orchestrator_planned",
               initiated_by_member_id,
               {"project_id":project_id,"task_id":task_id,"workflow_run_id":workflow_run_id,
                "stage_key":stage_key,"profile_key":profile_key,"status":"PLANNED",
                "idempotency_key":idempotency_key},timestamp)
    return dict(row),created

def update_execution_dispatch_control(
    c, *, tenant_id: str, project_id: str, execution_id: str,
    actor_member_id: str, action: str, timestamp: str,
    reason: str | None = None, priority: int | None = None,
) -> dict[str, Any] | None:
    """Pause/resume an unclaimed execution or adjust its dispatch priority."""
    row = c.execute(
        """SELECT * FROM workflow_agent_executions
           WHERE tenant_id=? AND project_id=? AND id=?""",
        (tenant_id, project_id, execution_id),
    ).fetchone()
    if not row:
        return None
    if row["status"] != "PLANNED" or row["worker_outcome"] is not None:
        raise ValueError("Only pending PLANNED executions can be dispatch-controlled")
    if row["worker_id"] is not None or row["lease_token"] is not None or row["lease_expires_at"] is not None:
        raise ValueError("Execution has been claimed by a Worker and cannot be dispatch-controlled")
    if action == "PAUSE":
        if row["dispatch_paused_at"] is not None:
            raise ValueError("Execution is already dispatch-paused")
        changed = c.execute(
            """UPDATE workflow_agent_executions
               SET dispatch_paused_at=?,dispatch_paused_by=?,dispatch_pause_reason=?,updated_at=?
               WHERE tenant_id=? AND project_id=? AND id=? AND status='PLANNED'
                 AND worker_outcome IS NULL AND worker_id IS NULL
                 AND lease_token IS NULL AND lease_expires_at IS NULL
                 AND dispatch_paused_at IS NULL""",
            (timestamp, actor_member_id, reason, timestamp, tenant_id, project_id, execution_id),
        )
        event_type, payload = "workflow.agent_execution.dispatch_paused", {"reason": reason}
    elif action == "RESUME":
        if row["dispatch_paused_at"] is None:
            raise ValueError("Execution is not dispatch-paused")
        changed = c.execute(
            """UPDATE workflow_agent_executions
               SET dispatch_paused_at=NULL,dispatch_paused_by=NULL,
                   dispatch_pause_reason=NULL,updated_at=?
               WHERE tenant_id=? AND project_id=? AND id=? AND status='PLANNED'
                 AND worker_outcome IS NULL AND worker_id IS NULL
                 AND lease_token IS NULL AND lease_expires_at IS NULL
                 AND dispatch_paused_at IS NOT NULL""",
            (timestamp, tenant_id, project_id, execution_id),
        )
        event_type, payload = "workflow.agent_execution.dispatch_resumed", {}
    elif action == "SET_PRIORITY":
        if not isinstance(priority, int) or isinstance(priority, bool) or not -100 <= priority <= 100:
            raise ValueError("Priority must be an integer between -100 and 100")
        changed = c.execute(
            """UPDATE workflow_agent_executions SET dispatch_priority=?,updated_at=?
               WHERE tenant_id=? AND project_id=? AND id=? AND status='PLANNED'
                 AND worker_outcome IS NULL AND worker_id IS NULL
                 AND lease_token IS NULL AND lease_expires_at IS NULL""",
            (priority, timestamp, tenant_id, project_id, execution_id),
        )
        event_type, payload = "workflow.agent_execution.dispatch_priority_changed", {"priority": priority}
    else:
        raise ValueError("Unsupported dispatch action")
    if changed.rowcount != 1:
        raise ValueError("Execution dispatch state changed; refresh and retry")
    _event(c, execution_id, tenant_id, event_type, actor_member_id, payload, timestamp)
    updated = c.execute(
        """SELECT id,dispatch_priority,dispatch_paused_at,dispatch_paused_by,
                  dispatch_pause_reason,updated_at
           FROM workflow_agent_executions WHERE tenant_id=? AND project_id=? AND id=?""",
        (tenant_id, project_id, execution_id),
    ).fetchone()
    return dict(updated)
