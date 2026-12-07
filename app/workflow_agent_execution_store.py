"""Persistence primitives for guarded Workflow Agent execution records.

Only metadata and redacted outcome summaries are stored. This module does not
dispatch Agents, load credentials, or store prompts / artifact contents.
"""
from __future__ import annotations

import json
import uuid
from typing import Any

_TERMINAL = frozenset({"DRY_RUN", "FAILED", "CANCELLED"})


def ensure_workflow_agent_execution_schema(conn) -> None:
    """Create the SQLite schema. PostgreSQL is managed by Alembic migration 0053."""
    with conn() as c:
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
    c.execute(
        """INSERT OR IGNORE INTO workflow_agent_executions
           (id,tenant_id,project_id,task_id,workflow_run_id,stage_key,profile_key,
            initiated_by_member_id,idempotency_key,status,timeout_seconds,max_retries,
            retry_delay_seconds,result_json,created_at,updated_at)
           VALUES(?,?,?,?,?,?,?,?,?,'PLANNED',?,?,?,'{}',?,?)""",
        (execution_id, plan.tenant_id, plan.project_id, plan.task_id,
         plan.workflow_run_id, plan.stage_key, plan.profile_key,
         plan.initiated_by_member_id, plan.idempotency_key, plan.timeout_seconds,
         plan.max_retries, plan.retry_delay_seconds, timestamp, timestamp),
    )
    created = c.execute("SELECT changes() AS changed").fetchone()["changed"] == 1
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
    c.execute(
        """UPDATE workflow_agent_executions
           SET status='DRY_RUN',result_json=?,updated_at=?
           WHERE tenant_id=? AND id=? AND status='PLANNED'""",
        (encoded, timestamp, tenant_id, execution_id),
    )
    changed = c.execute("SELECT changes() AS changed").fetchone()["changed"]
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
