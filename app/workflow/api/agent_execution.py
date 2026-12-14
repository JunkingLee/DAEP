"""Member observability and authenticated Worker lease APIs for Agent executions.

Worker routes claim, renew, and report outcomes for leases. A live lease owner may read
only its linked project/task/requirement context; credentials and artifact contents remain private.
"""

from __future__ import annotations

import json
import os
import re
import uuid
from urllib.parse import urlparse
from typing import Optional

from datetime import datetime, timedelta, timezone

from fastapi import Body, Header, HTTPException

from app.workflow.stores.agent_execution import list_execution_artifacts, _worker_event, _retry_artifact_lineage
from app.integrations.tapd.client import TapdApiError, TapdClient, TapdConfig


def _completion_orchestration_decision(c, *, tenant_id: str, project_id: str,
                                       task_id: str, workflow_run_id: str) -> Optional[dict]:
    """Re-evaluate the owning Workflow after a Worker result; never advances it."""
    run = c.execute(
        """SELECT id,status,current_stage_key,workflow_snapshot_json
           FROM workflow_runs
           WHERE tenant_id=? AND project_id=? AND task_id=? AND id=?""",
        (tenant_id, project_id, task_id, workflow_run_id),
    ).fetchone()
    if not run:
        return None
    try:
        snapshot = json.loads(run["workflow_snapshot_json"] or "[]")
    except (TypeError, ValueError):
        snapshot = []
    rows = c.execute(
        """SELECT id,stage_key,status,worker_outcome,attempt_count,max_retries,available_at,superseded_by_execution_id
           FROM workflow_agent_executions
           WHERE tenant_id=? AND project_id=? AND task_id=? AND workflow_run_id=?
             AND superseded_by_execution_id IS NULL
           ORDER BY created_at,id""",
        (tenant_id, project_id, task_id, workflow_run_id),
    ).fetchall()
    executions = []
    for row in rows:
        artifacts = c.execute(
            """SELECT id,review_status FROM workflow_agent_execution_artifacts
               WHERE tenant_id=? AND execution_id=? ORDER BY created_at,id""",
            (tenant_id, row["id"]),
        ).fetchall()
        executions.append({**dict(row), "artifacts": [dict(item) for item in artifacts]})
    from app.workflow.engine.orchestrator import evaluate_workflow_orchestration
    decision = evaluate_workflow_orchestration(
        workflow_snapshot=snapshot,
        current_stage_key=run["current_stage_key"],
        executions=executions,
    )
    if run["status"] != "ACTIVE":
        decision = {
            **decision,
            "decision": "RUN_NOT_ACTIVE",
            "action": "NO_AUTOMATIC_ACTION",
            "blockers": [{"reason": "WORKFLOW_RUN_IS_" + run["status"]}],
        }
    return {"workflow_run_id": workflow_run_id, "run_status": run["status"],
            **decision, "stage_advanced": False}

def _public_execution(row: dict, artifacts: Optional[list] = None) -> dict:
    """Return the stable, non-sensitive execution projection."""
    try:
        result = json.loads(row.get("result_json") or "{}")
    except (TypeError, ValueError):
        result = {}
    return {
        "id": row["id"],
        "tenant_id": row["tenant_id"],
        "project_id": row["project_id"],
        "task_id": row["task_id"],
        "workflow_run_id": row["workflow_run_id"],
        "step_instance_id": row.get("step_instance_id"),
        "stage_key": row["stage_key"],
        "profile_key": row["profile_key"],
        "initiated_by_member_id": row["initiated_by_member_id"],
        "idempotency_key": row["idempotency_key"],
        "status": row["status"],
        "timeout_seconds": row["timeout_seconds"],
        "max_retries": row["max_retries"],
        "retry_delay_seconds": row["retry_delay_seconds"],
        "result": {
            key: result[key]
            for key in ("message", "timeout_seconds", "max_retries", "retry_delay_seconds")
            if key in result
        },
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "worker_id": row.get("worker_id"),
        "lease_expires_at": row.get("lease_expires_at"),
        "heartbeat_at": row.get("heartbeat_at"),
        "attempt_count": row.get("attempt_count", 0),
        "worker_outcome": row.get("worker_outcome"),
        "worker_result": json.loads(row.get("worker_result_json") or "{}"),
        "worker_finished_at": row.get("worker_finished_at"),
        "retry_of_execution_id": row.get("retry_of_execution_id"),
        "available_at": row.get("available_at"),
        "dispatch_priority": row.get("dispatch_priority", 0),
        "dispatch_paused_at": row.get("dispatch_paused_at"),
        "dispatch_paused_by": row.get("dispatch_paused_by"),
        "dispatch_pause_reason": row.get("dispatch_pause_reason"),
        "superseded_by_execution_id": row.get("superseded_by_execution_id"),
        "source_artifacts": row.get("source_artifacts") or [],
        "lineage_chain": row.get("lineage_chain") or [],
        "artifacts": artifacts or [],
    }


def _public_event(row: dict) -> dict:
    try:
        payload = json.loads(row["payload_json"] or "{}")
    except (TypeError, ValueError):
        payload = {}
    return {
        "event_type": row["event_type"],
        "actor_member_id": row.get("actor_member_id"),
        "actor_type": row.get("actor_type", "MEMBER"),
        "worker_id": row.get("worker_id"),
        "payload": payload,
        "created_at": row["created_at"],
    }


def register_workflow_agent_execution_routes(
    app,
    conn,
    actor,
    require_project_access,
    require_task_access,
    require_worker=None,
    now=None,
    enqueue_notification=None,
    tapd_client_factory=TapdClient,
):
    """Register tenant/project-authorized, read-only execution observability."""

    def _member_actor(authorization):
        current = actor(authorization)
        if current.get("actor_type") != "MEMBER":
            raise HTTPException(403, "Member authentication required")
        return current

    def _stamp():
        return now() if now else datetime.now(timezone.utc).isoformat()

    def _worker_audit(c, worker_id, tenant_id, project_id, actor_id, event_type, stamp, details=None):
        c.execute("""INSERT INTO workflow_worker_events
            (id,worker_id,tenant_id,project_id,actor_member_id,event_type,details_json,created_at)
            VALUES(?,?,?,?,?,?,?,?)""",
            ("wke_" + uuid.uuid4().hex, worker_id, tenant_id, project_id, actor_id,
             event_type, json.dumps(details or {}, ensure_ascii=False), stamp))

    def _worker_health(status, last_seen_at, stamp):
        if status in ("REVOKED", "MAINTENANCE", "DRAINING", "OFFLINE"): return status
        if not last_seen_at: return "UNKNOWN"
        try:
            seen = datetime.fromisoformat(str(last_seen_at).replace("Z", "+00:00"))
            current = datetime.fromisoformat(str(stamp).replace("Z", "+00:00"))
            if seen.tzinfo is None: seen = seen.replace(tzinfo=timezone.utc)
            if current.tzinfo is None: current = current.replace(tzinfo=timezone.utc)
            threshold = max(30, min(int(os.getenv("DAEP_WORKER_HEARTBEAT_STALE_SECONDS", "180")), 86400))
            return "HEALTHY" if current - seen < timedelta(seconds=threshold) else "STALE"
        except (TypeError, ValueError): return "UNKNOWN"

    @app.post("/api/v1/projects/{project_id}/workflow-workers")
    def create_workflow_worker(project_id: str, payload: dict = Body(default={}), authorization: str = Header(None)):
        current = _member_actor(authorization)
        name = str(payload.get("name") or "").strip()
        if not name or len(name) > 120:
            raise HTTPException(422, "name is required and must be at most 120 characters")
        max_concurrency = payload.get("max_concurrency", 5)
        if not isinstance(max_concurrency, int) or isinstance(max_concurrency, bool) or not 1 <= max_concurrency <= 100:
            raise HTTPException(422, "max_concurrency must be between 1 and 100")
        capabilities = payload.get("capabilities", [])
        if not isinstance(capabilities, list) or len(capabilities) > 50 or any(not isinstance(x, str) or len(x) > 80 for x in capabilities):
            raise HTTPException(422, "capabilities must be a list of at most 50 short strings")
        stamp = _stamp()
        worker_id = "wkr_" + uuid.uuid4().hex
        raw_token = "daep_wk_" + uuid.uuid4().hex + uuid.uuid4().hex
        token_hash = __import__("hashlib").sha256(raw_token.encode()).hexdigest()
        with conn() as c:
            _worker_admin_context(c, project_id, current)
            c.execute("INSERT INTO workflow_workers(id,tenant_id,project_id,name,status,token_hash,capabilities_json,max_concurrency,created_by_member_id,created_at,updated_at) VALUES(?,?,?,?,'ACTIVE',?,?,?,?,?,?)",
                (worker_id, current.get("tenant_id", "tenant-default"), project_id, name, token_hash,
                 json.dumps(sorted(set(capabilities))), max_concurrency, current["id"], stamp, stamp))
        return {"id": worker_id, "project_id": project_id, "name": name, "status": "ACTIVE",
                "max_concurrency": max_concurrency, "capabilities": sorted(set(capabilities)),
                "created_at": stamp, "token": raw_token, "token_once": True}

    @app.get("/api/v1/projects/{project_id}/workflow-workers/list")
    def list_workflow_workers(project_id: str, authorization: str = Header(None)):
        current = _member_actor(authorization)
        with conn() as c:
            _project_context(c, project_id, current)
            rows = c.execute("""SELECT id,project_id,name,status,capabilities_json,max_concurrency,
                created_at,updated_at,last_seen_at FROM workflow_workers
                WHERE tenant_id=? AND project_id=? ORDER BY created_at DESC,id""",
                (current.get("tenant_id", "tenant-default"), project_id)).fetchall()
        stamp = _stamp()
        items = []
        for row in rows:
            item = dict(row)
            try: item["capabilities"] = json.loads(item.pop("capabilities_json") or "[]")
            except (TypeError, ValueError): item["capabilities"] = []
            item["health"] = _worker_health(item["status"], item.get("last_seen_at"), stamp)
            items.append(item)
        try:
            stale_seconds = max(30, min(int(os.getenv("DAEP_WORKER_HEARTBEAT_STALE_SECONDS", "180")), 86400))
        except ValueError:
            stale_seconds = 180
        return {"items": items, "count": len(items), "as_of": stamp,
                "heartbeat_stale_seconds": stale_seconds}

    @app.get("/api/v1/projects/{project_id}/workflow-workers/metrics")
    def get_workflow_worker_metrics(
        project_id: str, days: int = 30, worker_id: str | None = None,
        authorization: str = Header(None),
    ):
        """Aggregate completed Worker-reported outcomes; claims and planned rows are not results."""
        current = _member_actor(authorization)
        if days not in (7, 30, 90):
            raise HTTPException(422, "days must be one of 7, 30, or 90")
        if worker_id and (len(worker_id) > 128 or not worker_id.startswith("wkr_")):
            raise HTTPException(422, "worker_id is invalid")
        stamp = _stamp()
        try:
            now_dt = datetime.fromisoformat(str(stamp).replace("Z", "+00:00"))
            if now_dt.tzinfo is None:
                now_dt = now_dt.replace(tzinfo=timezone.utc)
        except (TypeError, ValueError):
            now_dt = datetime.now(timezone.utc)
        cutoff = (now_dt - timedelta(days=days)).isoformat()
        with conn() as c:
            project = _project_context(c, project_id, current)
            clauses = [
                "tenant_id=?", "project_id=?", "worker_id IS NOT NULL",
                "worker_outcome IN ('SUCCEEDED','FAILED')",
                "worker_finished_at IS NOT NULL", "worker_finished_at >= ?",
            ]
            args = [project["tenant_id"], project_id, cutoff]
            if worker_id:
                clauses.append("worker_id=?")
                args.append(worker_id)
            rows = c.execute(
                f"""SELECT worker_id,worker_outcome,worker_started_at,worker_finished_at
                    FROM workflow_agent_executions WHERE {" AND ".join(clauses)}
                    ORDER BY worker_finished_at,worker_id""",
                tuple(args),
            ).fetchall()
        grouped = {}
        for row in rows:
            key = row["worker_id"]
            bucket = grouped.setdefault(key, {
                "total": 0, "succeeded": 0, "failed": 0,
                "durations": [], "finished": [],
            })
            bucket["total"] += 1
            bucket["succeeded" if row["worker_outcome"] == "SUCCEEDED" else "failed"] += 1
            bucket["finished"].append(row["worker_finished_at"])
            if row["worker_started_at"]:
                try:
                    started = datetime.fromisoformat(str(row["worker_started_at"]).replace("Z", "+00:00"))
                    finished = datetime.fromisoformat(str(row["worker_finished_at"]).replace("Z", "+00:00"))
                    if started.tzinfo is None:
                        started = started.replace(tzinfo=timezone.utc)
                    if finished.tzinfo is None:
                        finished = finished.replace(tzinfo=timezone.utc)
                    elapsed = (finished - started).total_seconds()
                    if elapsed >= 0:
                        bucket["durations"].append(elapsed)
                except (TypeError, ValueError):
                    pass

        def metric(bucket):
            total = int(bucket["total"])
            succeeded = int(bucket["succeeded"])
            failed = int(bucket["failed"])
            durations = bucket["durations"]
            return {
                "total": total, "succeeded": succeeded, "failed": failed,
                "success_rate": round(succeeded / total * 100, 1) if total else 0.0,
                "failure_rate": round(failed / total * 100, 1) if total else 0.0,
                "average_duration_seconds": round(sum(durations) / len(durations), 1) if durations else None,
            }

        totals_bucket = {
            "total": sum(item["total"] for item in grouped.values()),
            "succeeded": sum(item["succeeded"] for item in grouped.values()),
            "failed": sum(item["failed"] for item in grouped.values()),
            "durations": [value for item in grouped.values() for value in item["durations"]],
        }
        return {
            "project_id": project_id, "days": days, "worker_id": worker_id,
            "generated_at": now_dt.isoformat(),
            "metric_scope": "worker-reported terminal outcomes; each retry attempt is counted separately",
            "totals": metric(totals_bucket),
            "workers": [
                {"worker_id": key, **metric(bucket),
                 "first_finished_at": min(bucket["finished"]) if bucket["finished"] else None,
                 "last_finished_at": max(bucket["finished"]) if bucket["finished"] else None}
                for key, bucket in sorted(grouped.items(), key=lambda pair: (-pair[1]["total"], pair[0]))
            ],
            "duration_note": "耗时仅使用 worker_started_at 至 worker_finished_at；缺少任一时间戳的执行不参与平均耗时计算。",
        }

    @app.get("/api/v1/projects/{project_id}/workflow-workers/{worker_id}/heartbeat-history")
    def list_workflow_worker_heartbeat_history(
        project_id: str, worker_id: str, limit: int = 100,
        authorization: str = Header(None),
    ):
        current = _member_actor(authorization)
        if not 1 <= limit <= 500:
            raise HTTPException(422, "limit must be between 1 and 500")
        with conn() as c:
            _project_context(c, project_id, current)
            worker = c.execute(
                "SELECT id FROM workflow_workers WHERE id=? AND tenant_id=? AND project_id=?",
                (worker_id, current.get("tenant_id", "tenant-default"), project_id),
            ).fetchone()
            if not worker:
                raise HTTPException(404, "Worker not found")
            rows = c.execute(
                """SELECT observed_at,active_executions,worker_status,drained,runtime_health
                   FROM workflow_worker_heartbeat_samples
                   WHERE tenant_id=? AND project_id=? AND worker_id=?
                   ORDER BY observed_at DESC LIMIT ?""",
                (current.get("tenant_id", "tenant-default"), project_id, worker_id, limit),
            ).fetchall()
        return {
            "worker_id": worker_id,
            "items": [
                {**dict(row), "drained": bool(row["drained"])}
                for row in rows
            ],
            "count": len(rows),
            "sample_interval_seconds": 60,
            "retention_days": 30,
            "runtime_health_note": "UNKNOWN 表示当前未接入 Agent Runtime 进程健康探测；Worker 心跳不代表 Runtime 进程健康。",
        }

    @app.get("/api/v1/projects/{project_id}/workflow-audit-events")
    def list_workflow_audit_events(
        project_id: str,
        limit: int = 50,
        offset: int = 0,
        worker_id: str | None = None,
        event_type: str | None = None,
        actor_member_id: str | None = None,
        workflow_run_id: str | None = None,
        since: str | None = None,
        until: str | None = None,
        authorization: str = Header(None),
    ):
        """Unified, read-only audit stream across Worker lifecycle and execution events."""
        current = _member_actor(authorization)
        if not 1 <= limit <= 200:
            raise HTTPException(422, "limit must be between 1 and 200")
        if offset < 0:
            raise HTTPException(422, "offset must be non-negative")
        for value, field in ((worker_id, "worker_id"), (event_type, "event_type"),
                             (actor_member_id, "actor_member_id"),
                             (workflow_run_id, "workflow_run_id")):
            if value is not None and (not value.strip() or len(value) > 160):
                raise HTTPException(422, f"{field} is invalid")
        def _parse_bound(value, field):
            if value is None:
                return None
            try:
                parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
                if parsed.tzinfo is None:
                    parsed = parsed.replace(tzinfo=timezone.utc)
                return parsed
            except (TypeError, ValueError):
                raise HTTPException(422, f"{field} must be an ISO-8601 timestamp")
        since_dt = _parse_bound(since, "since")
        until_dt = _parse_bound(until, "until")
        if since_dt and until_dt and since_dt > until_dt:
            raise HTTPException(422, "since must not be later than until")

        def _safe_payload(value):
            blocked = ("token", "secret", "credential", "authorization", "lease_key")
            if isinstance(value, dict):
                return {
                    str(key): ("[REDACTED]" if any(term in str(key).lower() for term in blocked)
                               else _safe_payload(item))
                    for key, item in value.items()
                }
            if isinstance(value, list):
                return [_safe_payload(item) for item in value]
            return value

        with conn() as c:
            project = _project_context(c, project_id, current)
            tenant_id = project["tenant_id"]
            events = []
            lifecycle = c.execute(
                """SELECT e.id,e.worker_id,e.actor_member_id,e.event_type,e.details_json,e.created_at,
                          NULL AS execution_id,NULL AS task_id,NULL AS workflow_run_id
                   FROM workflow_worker_events e
                   WHERE e.tenant_id=? AND e.project_id=?""",
                (tenant_id, project_id),
            ).fetchall()
            for row in lifecycle:
                item = dict(row)
                item["payload_json"] = item.pop("details_json")
                item["actor_type"] = "MEMBER"
                events.append(item)

            run_events = c.execute(
                """SELECT e.id,e.actor_member_id,e.actor_type,e.event_type,e.from_stage_key,
                          e.to_stage_key,e.comment,e.stage_snapshot_json,e.sequence_no,e.created_at,
                          e.workflow_run_id,e.task_id
                   FROM workflow_run_events e
                   JOIN workflow_runs r
                     ON r.id=e.workflow_run_id AND r.tenant_id=e.tenant_id
                   WHERE e.tenant_id=? AND e.project_id=?""",
                (tenant_id, project_id),
            ).fetchall()
            for row in run_events:
                item = dict(row)
                stage_snapshot = item.pop("stage_snapshot_json")
                try:
                    stage_snapshot = json.loads(stage_snapshot or "{}")
                except (TypeError, ValueError):
                    stage_snapshot = {}
                item["worker_id"] = None
                item["execution_id"] = None
                item["payload_json"] = json.dumps({
                    "from_stage_key": item.pop("from_stage_key"),
                    "to_stage_key": item.pop("to_stage_key"),
                    "comment": item.pop("comment") or "",
                    "stage_snapshot": stage_snapshot,
                    "sequence_no": item.pop("sequence_no"),
                }, ensure_ascii=False)
                events.append(item)

            member_events = c.execute(
                """SELECT e.id,x.worker_id,e.actor_member_id,e.event_type,e.payload_json,e.created_at,
                          e.execution_id,x.task_id,x.workflow_run_id
                   FROM workflow_agent_execution_events e
                   JOIN workflow_agent_executions x
                     ON x.id=e.execution_id AND x.tenant_id=e.tenant_id
                   WHERE e.tenant_id=? AND x.project_id=?""",
                (tenant_id, project_id),
            ).fetchall()
            for row in member_events:
                item = dict(row)
                item["actor_type"] = "MEMBER"
                events.append(item)

            worker_events = c.execute(
                """SELECT e.id,e.worker_id,NULL AS actor_member_id,e.event_type,e.payload_json,e.created_at,
                          e.execution_id,x.task_id,x.workflow_run_id
                   FROM workflow_agent_execution_worker_events e
                   JOIN workflow_agent_executions x
                     ON x.id=e.execution_id AND x.tenant_id=e.tenant_id
                   WHERE e.tenant_id=? AND x.project_id=?""",
                (tenant_id, project_id),
            ).fetchall()
            for row in worker_events:
                item = dict(row)
                item["actor_type"] = "WORKER"
                events.append(item)

        filtered = []
        for row in events:
            if worker_id and row.get("worker_id") != worker_id:
                continue
            if event_type and row.get("event_type") != event_type:
                continue
            if actor_member_id and row.get("actor_member_id") != actor_member_id:
                continue
            if workflow_run_id and row.get("workflow_run_id") != workflow_run_id:
                continue
            try:
                created = datetime.fromisoformat(str(row["created_at"]).replace("Z", "+00:00"))
                if created.tzinfo is None:
                    created = created.replace(tzinfo=timezone.utc)
            except (TypeError, ValueError):
                continue
            if since_dt and created < since_dt:
                continue
            if until_dt and created > until_dt:
                continue
            try:
                payload = json.loads(row.get("payload_json") or "{}")
            except (TypeError, ValueError):
                payload = {}
            filtered.append({
                "id": row["id"], "event_type": row["event_type"],
                "actor_type": row["actor_type"], "actor_member_id": row.get("actor_member_id"),
                "worker_id": row.get("worker_id"), "execution_id": row.get("execution_id"),
                "workflow_run_id": row.get("workflow_run_id"), "task_id": row.get("task_id"),
                "payload": _safe_payload(payload), "created_at": row["created_at"],
            })
        filtered.sort(key=lambda item: (item["created_at"], item["id"]), reverse=True)
        total = len(filtered)
        items = filtered[offset:offset + limit]
        return {
            "project_id": project_id, "items": items, "total": total,
            "limit": limit, "offset": offset, "has_more": offset + len(items) < total,
            "read_only": True,
            "sources": ["workflow_worker_events", "workflow_run_events",
                        "workflow_agent_execution_events", "workflow_agent_execution_worker_events"],
        }

    @app.post("/api/v1/workflow-workers/{worker_id}/drain")
    def drain_workflow_worker(worker_id: str, payload: dict = Body(default={}), authorization: str = Header(None)):
        current = _member_actor(authorization)
        reason = str(payload.get("reason") or "").strip()
        if not reason or len(reason) > 500:
            raise HTTPException(422, "reason is required and must be at most 500 characters")
        stamp = _stamp()
        with conn() as c:
            row = c.execute("SELECT * FROM workflow_workers WHERE id=? AND tenant_id=?",
                (worker_id, current.get("tenant_id", "tenant-default"))).fetchone()
            if not row: raise HTTPException(404, "Worker not found")
            _worker_admin_context(c, row["project_id"], current)
            if row["status"] == "REVOKED": raise HTTPException(409, "Worker credential has been revoked")
            c.execute("UPDATE workflow_workers SET status='DRAINING',updated_at=? WHERE id=? AND status IN ('ACTIVE','DRAINING')", (stamp, worker_id))
            active = c.execute("""SELECT COUNT(*) AS n FROM workflow_agent_executions
                WHERE worker_id=? AND status='PLANNED' AND worker_outcome IS NULL AND lease_expires_at>?""",
                (worker_id, stamp)).fetchone()["n"]
            _worker_audit(c, worker_id, row["tenant_id"], row["project_id"], current["id"],
                          "DRAIN_REQUESTED", stamp, {"reason": reason, "active_executions": int(active)})
        return {"worker_id": worker_id, "status": "DRAINING", "active_executions": int(active),
                "new_claims_allowed": False, "reason": reason}

    @app.post("/api/v1/workflow-workers/{worker_id}/resume")
    def resume_workflow_worker(worker_id: str, authorization: str = Header(None)):
        current = _member_actor(authorization)
        stamp = _stamp()
        with conn() as c:
            row = c.execute("SELECT * FROM workflow_workers WHERE id=? AND tenant_id=?",
                (worker_id, current.get("tenant_id", "tenant-default"))).fetchone()
            if not row: raise HTTPException(404, "Worker not found")
            _worker_admin_context(c, row["project_id"], current)
            if row["status"] == "REVOKED": raise HTTPException(409, "Revoked Worker requires re-registration")
            c.execute("UPDATE workflow_workers SET status='ACTIVE',updated_at=? WHERE id=?", (stamp, worker_id))
            _worker_audit(c, worker_id, row["tenant_id"], row["project_id"], current["id"],
                          "RESUMED", stamp, {"previous_status": row["status"]})
        return {"worker_id": worker_id, "status": "ACTIVE"}

    @app.post("/api/v1/workflow-workers/{worker_id}/rotate-token")
    def rotate_workflow_worker_token(worker_id: str, authorization: str = Header(None)):
        current = _member_actor(authorization)
        stamp = _stamp()
        raw_token = "daep_wk_" + uuid.uuid4().hex + uuid.uuid4().hex
        token_hash = __import__("hashlib").sha256(raw_token.encode()).hexdigest()
        with conn() as c:
            row = c.execute("SELECT * FROM workflow_workers WHERE id=? AND tenant_id=?",
                (worker_id, current.get("tenant_id", "tenant-default"))).fetchone()
            if not row: raise HTTPException(404, "Worker not found")
            _worker_admin_context(c, row["project_id"], current)
            if row["status"] == "REVOKED": raise HTTPException(409, "Revoked Worker must be re-registered")
            active = c.execute("""SELECT COUNT(*) AS n FROM workflow_agent_executions
                WHERE worker_id=? AND status='PLANNED' AND worker_outcome IS NULL AND lease_expires_at>?""",
                (worker_id, stamp)).fetchone()["n"]
            if int(active): raise HTTPException(409, "Drain the Worker and wait for all active leases to finish before rotating its token")
            c.execute("UPDATE workflow_workers SET token_hash=?,status='OFFLINE',updated_at=? WHERE id=?",
                      (token_hash, stamp, worker_id))
            _worker_audit(c, worker_id, row["tenant_id"], row["project_id"], current["id"], "TOKEN_ROTATED", stamp)
        return {"worker_id": worker_id, "status": "OFFLINE", "token": raw_token, "token_once": True,
                "message": "Old token is invalid immediately. Install the new token, then resume the Worker."}

    @app.post("/api/v1/workflow-workers/{worker_id}/revoke")
    def revoke_workflow_worker(worker_id: str, payload: dict = Body(default={}), authorization: str = Header(None)):
        current = _member_actor(authorization)
        reason = str(payload.get("reason") or "").strip()
        if not reason or len(reason) > 500: raise HTTPException(422, "reason is required and must be at most 500 characters")
        stamp = _stamp()
        with conn() as c:
            row = c.execute("SELECT * FROM workflow_workers WHERE id=? AND tenant_id=?",
                (worker_id, current.get("tenant_id", "tenant-default"))).fetchone()
            if not row: raise HTTPException(404, "Worker not found")
            _worker_admin_context(c, row["project_id"], current)
            if row["status"] == "REVOKED": raise HTTPException(409, "Worker is already revoked")
            c.execute("UPDATE workflow_workers SET status='REVOKED',updated_at=? WHERE id=?", (stamp, worker_id))
            _worker_audit(c, worker_id, row["tenant_id"], row["project_id"], current["id"], "REVOKED", stamp, {"reason": reason})
        return {"worker_id": worker_id, "status": "REVOKED", "active_leases_preserved": True,
                "warning": "凭证已立即失效；不会自动终止外部 Runtime，现有租约须按租约规则处理。"}

    @app.post("/api/v1/workflow-workers/{worker_id}/maintenance")
    def set_workflow_worker_maintenance(worker_id: str, payload: dict = Body(default={}), authorization: str = Header(None)):
        current = _member_actor(authorization)
        enabled = payload.get("enabled")
        reason = str(payload.get("reason") or "").strip()
        if not isinstance(enabled, bool) or (enabled and (not reason or len(reason) > 500)):
            raise HTTPException(422, "enabled must be boolean; enabling maintenance requires a reason")
        stamp = _stamp()
        with conn() as c:
            row = c.execute("SELECT * FROM workflow_workers WHERE id=? AND tenant_id=?",
                (worker_id, current.get("tenant_id", "tenant-default"))).fetchone()
            if not row: raise HTTPException(404, "Worker not found")
            _worker_admin_context(c, row["project_id"], current)
            if row["status"] == "REVOKED": raise HTTPException(409, "Worker credential has been revoked")
            if enabled and row["status"] not in ("ACTIVE", "MAINTENANCE"):
                raise HTTPException(409, "Drain or resume the Worker before changing maintenance state")
            if not enabled and row["status"] != "MAINTENANCE":
                raise HTTPException(409, "Worker is not in maintenance")
            status = "MAINTENANCE" if enabled else "ACTIVE"
            c.execute("UPDATE workflow_workers SET status=?,updated_at=? WHERE id=?", (status, stamp, worker_id))
            _worker_audit(c, worker_id, row["tenant_id"], row["project_id"], current["id"],
                "MAINTENANCE_ENABLED" if enabled else "MAINTENANCE_DISABLED", stamp, {"reason": reason} if reason else {})
        return {"worker_id": worker_id, "status": status, "new_claims_allowed": not enabled}

    @app.post("/internal/v1/workflow-workers/heartbeat")
    def heartbeat_workflow_worker(authorization: str = Header(None)):
        if require_worker is None: raise HTTPException(503, "Worker execution protocol is not configured")
        identity = require_worker(authorization)
        if not isinstance(identity, dict): raise HTTPException(401, "A registered Worker credential is required")
        stamp = _stamp()
        with conn() as c:
            row = c.execute("SELECT id,tenant_id,project_id,status FROM workflow_workers WHERE id=?", (identity["worker_id"],)).fetchone()
            if not row: raise HTTPException(401, "Worker identity is no longer registered")
            active = c.execute("""SELECT COUNT(*) AS n FROM workflow_agent_executions
                WHERE worker_id=? AND status='PLANNED' AND worker_outcome IS NULL AND lease_expires_at>?""",
                (identity["worker_id"], stamp)).fetchone()["n"]
            status = row["status"]
            if status == "DRAINING" and int(active) == 0: status = "OFFLINE"
            c.execute("UPDATE workflow_workers SET status=?,last_seen_at=?,updated_at=? WHERE id=?",
                (status, stamp, stamp, identity["worker_id"]))
            previous = c.execute(
                """SELECT observed_at FROM workflow_worker_heartbeat_samples
                   WHERE worker_id=? ORDER BY observed_at DESC LIMIT 1""",
                (identity["worker_id"],),
            ).fetchone()
            should_sample = not previous
            if previous:
                try:
                    prior_at = datetime.fromisoformat(str(previous["observed_at"]).replace("Z", "+00:00"))
                    current_at = datetime.fromisoformat(str(stamp).replace("Z", "+00:00"))
                    if prior_at.tzinfo is None: prior_at = prior_at.replace(tzinfo=timezone.utc)
                    if current_at.tzinfo is None: current_at = current_at.replace(tzinfo=timezone.utc)
                    should_sample = (current_at - prior_at).total_seconds() >= 60
                except (TypeError, ValueError):
                    should_sample = True
            if should_sample:
                c.execute(
                    """INSERT INTO workflow_worker_heartbeat_samples
                       (id,worker_id,tenant_id,project_id,observed_at,active_executions,
                        worker_status,drained,runtime_health)
                       VALUES(?,?,?,?,?,?,?,?, 'UNKNOWN')""",
                    ("wkhs_" + uuid.uuid4().hex, identity["worker_id"], row["tenant_id"],
                     row["project_id"], stamp, int(active), status, 1 if status == "OFFLINE" else 0),
                )
                cutoff = (datetime.fromisoformat(stamp.replace("Z", "+00:00")) -
                          timedelta(days=30)).isoformat()
                c.execute(
                    "DELETE FROM workflow_worker_heartbeat_samples WHERE worker_id=? AND observed_at<?",
                    (identity["worker_id"], cutoff),
                )
        return {"worker_id": identity["worker_id"], "status": status,
                "active_executions": int(active), "drained": status == "OFFLINE",
                "runtime_health": "UNKNOWN"}

    def _lease_expiry(stamp, seconds):
        return (datetime.fromisoformat(stamp) + timedelta(seconds=seconds)).isoformat()

    def _project_context(c, project_id, current):
        require_project_access(c, project_id, current)
        project = c.execute(
            "SELECT tenant_id,status FROM projects WHERE id=?",
            (project_id,),
        ).fetchone()
        if not project:
            raise HTTPException(404, "Project not found")
        if project["tenant_id"] != current.get("tenant_id", "tenant-default") and not (
            current.get("role") == "admin" and current.get("tenant_id") == "tenant-default"
        ):
            raise HTTPException(404, "Project not found")
        return project

    def _worker_admin_context(c, project_id, current):
        project = _project_context(c, project_id, current)
        if current.get("role") != "admin":
            membership = c.execute(
                "SELECT role FROM project_members WHERE project_id=? AND member_id=?",
                (project_id, current["id"]),
            ).fetchone()
            if not membership or membership["role"] not in ("owner", "manager"):
                raise HTTPException(403, "Project Owner or Manager permission required for Worker administration")
        return project

    @app.post("/internal/v1/workflow-agent-executions/interventions/reminders/dispatch")
    def dispatch_workflow_agent_intervention_reminders(authorization: str = Header(None)):
        """Queue idempotent 24h/72h reminders for active human interventions."""
        if require_worker is None:
            raise HTTPException(503, "Worker execution protocol is not configured")
        require_worker(authorization)
        if enqueue_notification is None:
            raise HTTPException(503, "Notification delivery is not configured")
        stamp = _stamp()
        now_dt = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
        if now_dt.tzinfo is None:
            now_dt = now_dt.replace(tzinfo=timezone.utc)
        queued = 0
        examined = 0
        with conn() as c:
            rows = c.execute(
                """SELECT e.id,e.tenant_id,e.project_id,e.task_id,e.workflow_run_id,
                          e.worker_finished_at,e.updated_at,e.created_at,e.assigned_to_member_id,
                          t.title AS task_title,r.title AS requirement_title
                   FROM workflow_agent_executions e
                   JOIN workflow_runs wr ON wr.id=e.workflow_run_id
                     AND wr.tenant_id=e.tenant_id AND wr.project_id=e.project_id
                     AND wr.task_id=e.task_id AND wr.status='ACTIVE'
                   JOIN tasks t ON t.id=e.task_id
                   JOIN requirements r ON r.id=t.requirement_id AND r.project_id=e.project_id
                   WHERE e.superseded_by_execution_id IS NULL
                     AND COALESCE(e.intervention_status,'OPEN') <> 'RESOLVED'
                     AND ((e.worker_outcome='FAILED' AND e.attempt_count>e.max_retries)
                       OR EXISTS (SELECT 1 FROM workflow_agent_execution_artifacts a
                                  WHERE a.tenant_id=e.tenant_id AND a.execution_id=e.id
                                    AND a.review_status='REJECTED'))
                     AND wr.id=(SELECT ar.id FROM workflow_runs ar
                       WHERE ar.tenant_id=e.tenant_id AND ar.project_id=e.project_id
                         AND ar.task_id=e.task_id AND ar.status='ACTIVE'
                       ORDER BY ar.started_at DESC,ar.id DESC LIMIT 1)
                   ORDER BY e.updated_at,e.id"""
            ).fetchall()
            for row in rows:
                artifact = c.execute(
                    """SELECT MIN(reviewed_at) AS reviewed_at
                       FROM workflow_agent_execution_artifacts
                       WHERE tenant_id=? AND execution_id=? AND review_status='REJECTED'""",
                    (row["tenant_id"], row["id"]),
                ).fetchone()
                since = artifact["reviewed_at"] if artifact and artifact["reviewed_at"] else None
                since = since or row["worker_finished_at"] or row["updated_at"] or row["created_at"]
                try:
                    since_dt = datetime.fromisoformat(str(since).replace("Z", "+00:00"))
                    if since_dt.tzinfo is None:
                        since_dt = since_dt.replace(tzinfo=timezone.utc)
                    age_seconds = max(0, int((now_dt - since_dt).total_seconds()))
                except (TypeError, ValueError):
                    continue
                examined += 1
                thresholds = [hours for hours in (24, 72) if age_seconds >= hours * 3600]
                if not thresholds:
                    continue
                recipients = c.execute(
                    """SELECT pm.member_id FROM project_members pm
                       JOIN members m ON m.id=pm.member_id AND m.tenant_id=?
                       WHERE pm.project_id=? AND pm.member_id=?
                         AND pm.role IN ('owner','manager','reviewer')""",
                    (row["tenant_id"], row["project_id"], row["assigned_to_member_id"]),
                ).fetchall() if row["assigned_to_member_id"] else []
                for hours in thresholds:
                    level = "超过 72 小时" if hours == 72 else "超过 24 小时"
                    title = "Workflow 异常仍待人工处理"
                    content = (f"任务「{row['task_title']}」关联需求「{row['requirement_title']}」"
                               f"存在 Agent 执行异常，已{level}。请负责人检查异常并决定后续处理。")
                    for recipient in recipients:
                        message_id = enqueue_notification(
                            c, recipient["member_id"], row["tenant_id"], row["task_id"],
                            row["project_id"], "WORKFLOW_AGENT_INTERVENTION_REMINDER",
                            title, content, "HIGH" if hours == 72 else "NORMAL",
                            idempotency_key=(f"workflow-agent-intervention:{row['id']}:"
                                             f"{hours}h:{recipient['member_id']}"),
                        )
                        if message_id:
                            queued += 1
        return {"examined": examined, "dispatched": queued, "thresholds_hours": [24, 72]}

    @app.post("/internal/v1/workflow-agent-executions/claim")
    def claim_workflow_agent_executions(payload: dict = Body(default={}), authorization: str = Header(None)):
        if require_worker is None:
            raise HTTPException(503, "Worker execution protocol is not configured")
        identity = require_worker(authorization)
        if not isinstance(identity, dict):
            identity = None
        worker_id = identity["worker_id"] if identity else str(payload.get("worker_id") or "").strip()
        limit = payload.get("limit", 10)
        lease_seconds = payload.get("lease_seconds", 60)
        if not worker_id or len(worker_id) > 128:
            raise HTTPException(422, "worker_id is required and must be at most 128 characters")
        if not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= 50:
            raise HTTPException(422, "limit must be between 1 and 50")
        if not isinstance(lease_seconds, int) or isinstance(lease_seconds, bool) or not 10 <= lease_seconds <= 900:
            raise HTTPException(422, "lease_seconds must be between 10 and 900")
        from app.workflow.stores.agent_execution import (
            claim_execution_leases, lock_worker_claim_capacity,
        )
        try:
            max_concurrency = int(identity.get("max_concurrency")) if identity else int(os.getenv("DAEP_WORKER_MAX_CONCURRENCY", "5"))
        except (TypeError, ValueError):
            max_concurrency = 5
        max_concurrency = max(1, min(max_concurrency, 100))
        if identity and identity.get("status") != "ACTIVE":
            return {"items": [], "count": 0, "worker_id": identity["worker_id"], "max_concurrency": max_concurrency, "active_executions": 0, "worker_status": identity.get("status")}
        stamp = _stamp()
        with conn() as c:
            active_for_worker = lock_worker_claim_capacity(
                c, worker_id=worker_id, timestamp=stamp,
            )
            available_capacity = max(0, max_concurrency - active_for_worker)
            items = claim_execution_leases(c, worker_id=worker_id,
                limit=min(limit, available_capacity), lease_seconds=lease_seconds,
                timestamp=stamp, lease_expires_at=_lease_expiry(stamp, lease_seconds),
                project_id=identity.get("project_id") if identity else None,
                tenant_id=identity.get("tenant_id") if identity else None)
        return {"items": items, "count": len(items), "worker_id": worker_id,
                "max_concurrency": max_concurrency,
                "active_executions": active_for_worker + len(items)}

    @app.post("/internal/v1/workflow-agent-executions/{execution_id}/heartbeat")
    def heartbeat_workflow_agent_execution(execution_id: str, payload: dict = Body(default={}), authorization: str = Header(None)):
        if require_worker is None:
            raise HTTPException(503, "Worker execution protocol is not configured")
        identity = require_worker(authorization)
        if not isinstance(identity, dict):
            identity = None
        worker_id = identity["worker_id"] if identity else str(payload.get("worker_id") or "").strip()
        lease_token = str(payload.get("lease_token") or "").strip()
        lease_seconds = payload.get("lease_seconds", 60)
        if not worker_id or len(worker_id) > 128 or not lease_token or len(lease_token) > 128:
            raise HTTPException(422, "worker_id and lease_token are required")
        if not isinstance(lease_seconds, int) or isinstance(lease_seconds, bool) or not 10 <= lease_seconds <= 900:
            raise HTTPException(422, "lease_seconds must be between 10 and 900")
        from app.workflow.stores.agent_execution import heartbeat_execution_lease
        stamp = _stamp()
        with conn() as c:
            owner = c.execute(
                """SELECT tenant_id,project_id,task_id,workflow_run_id,step_instance_id
                   FROM workflow_agent_executions
                   WHERE id=? AND worker_id=? AND lease_token=? AND worker_outcome IS NULL""",
                (execution_id, worker_id, lease_token),
            ).fetchone()
            if not owner or (identity and (owner["tenant_id"] != identity["tenant_id"] or owner["project_id"] != identity["project_id"])):
                raise HTTPException(409, "Execution lease is missing, expired, or owned by another Worker")
            result = heartbeat_execution_lease(c, tenant_id=owner["tenant_id"], execution_id=execution_id,
                worker_id=worker_id, lease_token=lease_token, timestamp=stamp,
                lease_expires_at=_lease_expiry(stamp, lease_seconds))
            if result is None:
                raise HTTPException(409, "Execution lease is missing, expired, or owned by another Worker")
        return result


    @app.post("/internal/v1/workflow-agent-executions/{execution_id}/result")
    def report_workflow_agent_execution_result(
        execution_id: str, payload: dict = Body(default={}), authorization: str = Header(None)
    ):
        if require_worker is None:
            raise HTTPException(503, "Worker execution protocol is not configured")
        identity = require_worker(authorization)
        if not isinstance(identity, dict):
            identity = None
        worker_id = identity["worker_id"] if identity else str(payload.get("worker_id") or "").strip()
        lease_token = str(payload.get("lease_token") or "").strip()
        outcome = str(payload.get("outcome") or "").strip().upper()
        summary = str(payload.get("summary") or "").strip()
        artifacts = payload.get("artifacts", [])
        if not worker_id or len(worker_id) > 128 or not lease_token or len(lease_token) > 128:
            raise HTTPException(422, "worker_id and lease_token are required")
        if outcome not in ("SUCCEEDED", "FAILED"):
            raise HTTPException(422, "outcome must be SUCCEEDED or FAILED")
        if not summary or len(summary) > 2000:
            raise HTTPException(422, "summary is required and must be at most 2000 characters")
        if not isinstance(artifacts, list) or len(artifacts) > 20:
            raise HTTPException(422, "artifacts must be a list containing at most 20 items")
        validated_artifacts = []
        seen_keys = set()
        for item in artifacts:
            if not isinstance(item, dict):
                raise HTTPException(422, "each artifact must be an object")
            artifact_key = str(item.get("artifact_key") or "").strip()
            artifact_type = str(item.get("artifact_type") or "").strip().lower()
            title = str(item.get("title") or "").strip()
            uri = str(item.get("uri") or "").strip()
            commit_sha = item.get("commit_sha")
            metadata = item.get("metadata", {})
            if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,99}", artifact_key):
                raise HTTPException(422, "artifact_key must be 1-100 safe identifier characters")
            if artifact_key in seen_keys:
                raise HTTPException(422, "artifact_key values must be unique within an execution result")
            seen_keys.add(artifact_key)
            if not re.fullmatch(r"[a-z0-9][a-z0-9_.-]{0,79}", artifact_type):
                raise HTTPException(422, "artifact_type must be a 1-80 character lowercase identifier")
            if not title or len(title) > 200 or not uri or len(uri) > 2048:
                raise HTTPException(422, "artifact title and URI are required and must be within limits")
            parsed_uri = urlparse(uri)
            if parsed_uri.scheme not in ("https", "http", "git", "ssh") or not parsed_uri.netloc or parsed_uri.username or parsed_uri.password:
                raise HTTPException(422, "artifact URI must be an HTTP(S), Git, or SSH URI without embedded credentials")
            if commit_sha is not None and not re.fullmatch(r"[0-9a-fA-F]{7,40}", str(commit_sha)):
                raise HTTPException(422, "commit_sha must be a 7-40 character hexadecimal SHA")
            if not isinstance(metadata, dict):
                raise HTTPException(422, "artifact metadata must be an object")
            try:
                metadata_size = len(json.dumps(metadata, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
            except (TypeError, ValueError):
                raise HTTPException(422, "artifact metadata must contain JSON-compatible values")
            if metadata_size > 8192:
                raise HTTPException(422, "artifact metadata must not exceed 8192 bytes")
            validated_artifacts.append({
                "artifact_key": artifact_key, "artifact_type": artifact_type,
                "title": title, "uri": uri,
                "commit_sha": str(commit_sha) if commit_sha is not None else None,
                "metadata": metadata,
            })
        from app.workflow.stores.agent_execution import report_execution_result
        stamp = _stamp()
        with conn() as c:
            owner = c.execute(
                """SELECT tenant_id,project_id,task_id,workflow_run_id
                   FROM workflow_agent_executions
                   WHERE id=? AND worker_id=? AND lease_token=? AND worker_outcome IS NULL""",
                (execution_id, worker_id, lease_token),
            ).fetchone()
            if not owner or (identity and (owner["tenant_id"] != identity["tenant_id"] or owner["project_id"] != identity["project_id"])):
                raise HTTPException(409, "Execution lease is missing, expired, or owned by another Worker")
            try:
                result = report_execution_result(
                    c, tenant_id=owner["tenant_id"], execution_id=execution_id,
                    worker_id=worker_id, lease_token=lease_token, outcome=outcome,
                    summary=summary, timestamp=stamp, artifacts=validated_artifacts,
                )
            except ValueError as exc:
                raise HTTPException(422, str(exc)) from exc
            if result is None:
                raise HTTPException(409, "Execution lease is missing, expired, or owned by another Worker")
            result["orchestration"] = _completion_orchestration_decision(
                c, tenant_id=owner["tenant_id"], project_id=owner["project_id"],
                task_id=owner["task_id"], workflow_run_id=owner["workflow_run_id"],
            )
        return result

    @app.post("/internal/v1/workflow-agent-executions/{execution_id}/context")
    def get_workflow_agent_execution_context(
        execution_id: str, payload: dict = Body(default={}), authorization: str = Header(None)
    ):
        """Return only the task context for the current live lease owner."""
        if require_worker is None:
            raise HTTPException(503, "Worker execution protocol is not configured")
        require_worker(authorization)
        worker_id = str(payload.get("worker_id") or "").strip()
        lease_token = str(payload.get("lease_token") or "").strip()
        if not worker_id or len(worker_id) > 128 or not lease_token or len(lease_token) > 128:
            raise HTTPException(422, "worker_id and lease_token are required")
        stamp = _stamp()
        with conn() as c:
            row = c.execute(
                """SELECT e.tenant_id,e.project_id,e.task_id,e.workflow_run_id,
                          e.stage_key,e.profile_key,e.retry_of_execution_id,e.worker_id,e.lease_token,
                          e.lease_expires_at,e.worker_outcome,
                          p.name AS project_name,t.title AS task_title,
                          t.description AS task_description,t.status AS task_status,
                          r.title AS requirement_title,
                          r.description AS requirement_description,
                          r.acceptance_criteria
                   FROM workflow_agent_executions e
                   JOIN projects p ON p.id=e.project_id AND p.tenant_id=e.tenant_id
                   JOIN tasks t ON t.id=e.task_id
                   JOIN requirements r ON r.id=t.requirement_id AND r.project_id=p.id
                   WHERE e.id=? AND e.status='PLANNED' AND e.worker_outcome IS NULL
                     AND e.worker_id=? AND e.lease_token=? AND e.lease_expires_at>?""",
                (execution_id, worker_id, lease_token, stamp),
            ).fetchone()
            if not row:
                raise HTTPException(409, "Execution lease is missing, expired, or owned by another Worker")
            try:
                criteria = json.loads(row["acceptance_criteria"] or "[]")
            except (TypeError, ValueError):
                criteria = []
            if not isinstance(criteria, list):
                criteria = []
            criteria = [
                str(item).strip()[:2000]
                for item in criteria[:100]
                if isinstance(item, (str, int, float)) and str(item).strip()
            ]
            retry_feedback = []
            retry_lineage = []
            if row["retry_of_execution_id"]:
                retry_lineage = _retry_artifact_lineage(
                    c, tenant_id=row["tenant_id"], project_id=row["project_id"],
                    execution_id=row["retry_of_execution_id"],
                )
                rejected_rows = c.execute(
                    """SELECT id,artifact_key,artifact_type,title,uri,commit_sha,metadata_json,
                              review_comment,reviewed_by_member_id,reviewed_at
                       FROM workflow_agent_execution_artifacts
                       WHERE tenant_id=? AND execution_id=? AND review_status='REJECTED'
                       ORDER BY created_at,id""",
                    (row["tenant_id"], row["retry_of_execution_id"]),
                ).fetchall()
                retry_feedback = [
                    {
                        "artifact_id": item["id"],
                        "artifact_key": item["artifact_key"],
                        "artifact_type": item["artifact_type"],
                        "title": item["title"],
                        "uri": item["uri"],
                        "commit_sha": item["commit_sha"],
                        "metadata": json.loads(item["metadata_json"] or "{}"),
                        "review_comment": item["review_comment"] or "",
                        "reviewed_by_member_id": item["reviewed_by_member_id"],
                        "reviewed_at": item["reviewed_at"],
                    }
                    for item in rejected_rows
                ]
            c.execute(
                """INSERT INTO workflow_agent_execution_worker_events
                   (id,execution_id,tenant_id,worker_id,event_type,payload_json,created_at)
                   VALUES(?,?,?,?,?,?,?)""",
                (
                    "wfaw_evt_" + uuid.uuid4().hex,
                    execution_id, row["tenant_id"], worker_id,
                    "workflow.agent_execution.context_accessed",
                    json.dumps({"project_id": row["project_id"], "task_id": row["task_id"],
                                "fields": ["project", "task", "requirement", "acceptance_criteria", "retry_feedback", "retry_lineage"]},
                               sort_keys=True, separators=(",", ":")),
                    stamp,
                ),
            )
            return {
                "project": {"id": row["project_id"], "name": row["project_name"]},
                "task": {
                    "id": row["task_id"], "title": row["task_title"],
                    "description": row["task_description"] or "",
                    "status": row["task_status"],
                },
                "requirement": {
                    "title": row["requirement_title"],
                    "description": row["requirement_description"] or "",
                    "acceptance_criteria": criteria,
                },
                "execution": {
                    "id": execution_id, "workflow_run_id": row["workflow_run_id"],
                    "step_instance_id": row.get("step_instance_id"),
                    "stage_key": row["stage_key"], "profile_key": row["profile_key"],
                    "retry_of_execution_id": row["retry_of_execution_id"],
                    "retry_feedback": retry_feedback,
                    "retry_lineage": retry_lineage,
                },
            }

    @app.get("/api/v1/projects/{project_id}/workflow-agent-executions")
    def list_workflow_agent_executions(
        project_id: str,
        task_id: Optional[str] = None,
        workflow_run_id: Optional[str] = None,
        status: Optional[str] = None,
        limit: int = 50,
        offset: int = 0,
        authorization: str = Header(None),
    ):
        current = _member_actor(authorization)
        if limit < 1 or limit > 100:
            raise HTTPException(422, "limit must be between 1 and 100")
        if offset < 0:
            raise HTTPException(422, "offset must be non-negative")
        if status is not None and status not in ("PLANNED", "DRY_RUN", "FAILED", "CANCELLED"):
            raise HTTPException(422, "Unsupported execution status")

        with conn() as c:
            project = _project_context(c, project_id, current)
            if task_id:
                if require_task_access(c, task_id, current) is None:
                    pass
                task_project = c.execute(
                    """SELECT r.project_id FROM tasks t
                       JOIN requirements r ON r.id=t.requirement_id
                       WHERE t.id=?""",
                    (task_id,),
                ).fetchone()
                if not task_project or task_project["project_id"] != project_id:
                    raise HTTPException(404, "Task not found in project")

            clauses = ["tenant_id=?", "project_id=?"]
            args = [project["tenant_id"], project_id]
            if task_id:
                clauses.append("task_id=?")
                args.append(task_id)
            if workflow_run_id:
                if len(workflow_run_id) > 160:
                    raise HTTPException(422, "workflow_run_id is too long")
                clauses.append("workflow_run_id=?")
                args.append(workflow_run_id)
            if status:
                clauses.append("status=?")
                args.append(status)
            where = " AND ".join(clauses)

            total = c.execute(
                f"SELECT COUNT(*) AS n FROM workflow_agent_executions WHERE {where}",
                tuple(args),
            ).fetchone()["n"]
            rows = c.execute(
                f"""SELECT id,tenant_id,project_id,task_id,workflow_run_id,step_instance_id,stage_key,
                           profile_key,initiated_by_member_id,idempotency_key,status,
                           timeout_seconds,max_retries,retry_delay_seconds,result_json,worker_id,lease_expires_at,heartbeat_at,attempt_count,
                           worker_outcome,worker_result_json,worker_finished_at,
                           retry_of_execution_id,superseded_by_execution_id,
                           dispatch_priority,dispatch_paused_at,dispatch_paused_by,dispatch_pause_reason,
                           created_at,updated_at
                    FROM workflow_agent_executions
                    WHERE {where}
                    ORDER BY created_at DESC,id DESC
                    LIMIT ? OFFSET ?""",
                tuple(args) + (limit, offset),
            ).fetchall()

            return {
                "project_id": project_id,
                "items": [
                    _public_execution(
                        dict(row),
                        list_execution_artifacts(c, tenant_id=project["tenant_id"], execution_id=row["id"]),
                    )
                    for row in rows
                ],
                "total": total,
                "limit": limit,
                "offset": offset,
                "has_more": offset + len(rows) < total,
            }

    @app.get("/api/v1/projects/{project_id}/workflow-agent-executions/recovery")
    def list_workflow_agent_execution_recovery(project_id: str, limit: int = 50,
                                               authorization: str = Header(None)):
        current = _member_actor(authorization)
        if limit < 1 or limit > 100:
            raise HTTPException(422, "limit must be between 1 and 100")
        stamp = _stamp()
        with conn() as c:
            project = _project_context(c, project_id, current)
            rows = c.execute("""SELECT id,task_id,workflow_run_id,stage_key,profile_key,
                    worker_id,lease_expires_at,heartbeat_at,worker_started_at,
                    attempt_count,max_retries,CASE WHEN lease_recovery_state='NONE' THEN 'REQUIRED' ELSE lease_recovery_state END AS lease_recovery_state,lease_recovery_detected_at,
                    created_at
                FROM workflow_agent_executions
                WHERE tenant_id=? AND project_id=? AND status='PLANNED'
                  AND worker_outcome IS NULL AND worker_id IS NOT NULL
                  AND lease_expires_at IS NOT NULL AND lease_expires_at<=?
                  AND lease_recovery_state IN ('REQUIRED','NONE')
                ORDER BY lease_recovery_detected_at,id LIMIT ?""",
                (project["tenant_id"], project_id, stamp, limit)).fetchall()
        return {"project_id": project_id, "as_of": stamp,
                "items": [dict(row) for row in rows], "count": len(rows),
                "safety_note": "租约过期不代表外部 Agent Runtime 已停止；重新派发前必须由负责人确认旧 Runtime 已停止。"}

    @app.post("/api/v1/projects/{project_id}/workflow-agent-executions/{execution_id}/lease-recovery")
    def confirm_workflow_agent_execution_lease_recovery(
        project_id: str, execution_id: str, payload: dict = Body(default={}),
        authorization: str = Header(None),
    ):
        current = _member_actor(authorization)
        action = str(payload.get("action") or "").strip()
        reason = str(payload.get("reason") or "").strip()
        if action != "CONFIRM_RUNTIME_STOPPED":
            raise HTTPException(422, "action must be CONFIRM_RUNTIME_STOPPED")
        if len(reason) < 8 or len(reason) > 500:
            raise HTTPException(422, "reason must be between 8 and 500 characters")
        stamp = _stamp()
        with conn() as c:
            project = _project_context(c, project_id, current)
            _worker_admin_context(c, project_id, current)
            row = c.execute("""SELECT id,tenant_id,project_id,task_id,worker_id,
                    lease_token,lease_expires_at,attempt_count,max_retries,
                    lease_recovery_state,status,worker_outcome
                FROM workflow_agent_executions
                WHERE id=? AND tenant_id=? AND project_id=?""",
                (execution_id, project["tenant_id"], project_id)).fetchone()
            if not row:
                raise HTTPException(404, "Execution not found")
            if row["status"] != "PLANNED" or row["worker_outcome"] is not None:
                raise HTTPException(409, "Execution is no longer recoverable")
            if not row["worker_id"] or not row["lease_expires_at"]:
                raise HTTPException(409, "Execution has no expired Worker lease")
            if row["lease_expires_at"] > stamp:
                raise HTTPException(409, "Worker lease has not expired")
            if row["lease_recovery_state"] not in ("REQUIRED", "NONE"):
                raise HTTPException(409, "Lease recovery is not pending")
            if row["lease_recovery_state"] == "NONE":
                c.execute("UPDATE workflow_agent_executions SET lease_recovery_state='REQUIRED',lease_recovery_detected_at=?,updated_at=? WHERE id=? AND tenant_id=?", (stamp, stamp, execution_id, project["tenant_id"]))
                _worker_event(c, execution_id, project["tenant_id"], row["worker_id"], "workflow.agent_execution.lease_recovery_required", {"detected_by_member_id": current["id"], "warning": "Lease expiry does not prove the external Runtime has stopped"}, stamp)
            exhausted = int(row["attempt_count"] or 0) > int(row["max_retries"] or 0)
            if exhausted:
                c.execute("""UPDATE workflow_agent_executions
                    SET status='FAILED',failure_code='LEASE_EXPIRED_RETRIES_EXHAUSTED',
                        failure_message='Lease recovery confirmed by project manager after retry budget exhaustion',
                        lease_recovery_state='CLEARED',lease_recovery_resolved_at=?,
                        lease_recovery_resolved_by=?,lease_recovery_note=?,updated_at=?
                    WHERE id=? AND tenant_id=? AND lease_recovery_state='REQUIRED'""",
                    (stamp, current["id"], reason, stamp, execution_id, project["tenant_id"]))
                result_status = "FAILED"
            else:
                c.execute("""UPDATE workflow_agent_executions
                    SET worker_id=NULL,lease_token=NULL,lease_expires_at=NULL,heartbeat_at=NULL,
                        worker_started_at=NULL,available_at=?,lease_recovery_state='CLEARED',
                        lease_recovery_resolved_at=?,lease_recovery_resolved_by=?,
                        lease_recovery_note=?,updated_at=?
                    WHERE id=? AND tenant_id=? AND lease_recovery_state='REQUIRED'""",
                    (stamp, stamp, current["id"], reason, stamp, execution_id, project["tenant_id"]))
                result_status = "QUEUED"
            _worker_event(c, execution_id, project["tenant_id"], row["worker_id"],
                "workflow.agent_execution.lease_recovery_confirmed",
                {"actor_member_id": current["id"], "reason": reason,
                 "result": result_status, "attempt_count": row["attempt_count"]}, stamp)
        return {"execution_id": execution_id, "status": result_status,
                "confirmed_by": current["id"], "confirmed_at": stamp,
                "warning": "此操作仅在确认旧 Runtime 已停止后执行；系统无法远程证明或终止外部进程。"}

    @app.get("/api/v1/projects/{project_id}/workflow-agent-executions/queue")
    def get_workflow_agent_execution_queue(
        project_id: str,
        limit: int = 10,
        authorization: str = Header(None),
    ):
        """Read-only project queue and active Worker lease overview."""
        current = _member_actor(authorization)
        if limit < 1 or limit > 50:
            raise HTTPException(422, "limit must be between 1 and 50")
        stamp = _stamp()
        with conn() as c:
            project = _project_context(c, project_id, current)
            tenant_id = project["tenant_id"]
            base = "tenant_id=? AND project_id=?"
            args = (tenant_id, project_id)
            counts = c.execute(
                f"""SELECT
                    SUM(CASE WHEN status='PLANNED' AND worker_outcome IS NULL AND worker_id IS NULL
                        AND dispatch_paused_at IS NULL
                        AND (lease_expires_at IS NULL OR lease_expires_at<=?)
                        AND (available_at IS NULL OR available_at<=?) THEN 1 ELSE 0 END) AS queued,
                    SUM(CASE WHEN status='PLANNED' AND worker_outcome IS NULL
                        AND lease_expires_at>? THEN 1 ELSE 0 END) AS leased,
                    SUM(CASE WHEN status='PLANNED' AND worker_outcome IS NULL
                        AND available_at>? AND (lease_expires_at IS NULL OR lease_expires_at<=?) THEN 1 ELSE 0 END) AS delayed,
                    SUM(CASE WHEN status='PLANNED' AND worker_outcome IS NULL
                        AND worker_id IS NOT NULL AND lease_expires_at IS NOT NULL
                        AND lease_expires_at<=? THEN 1 ELSE 0 END) AS expired,
                    SUM(CASE WHEN status='PLANNED' AND worker_outcome IS NULL
                        AND dispatch_paused_at IS NOT NULL THEN 1 ELSE 0 END) AS paused,
                    SUM(CASE WHEN status='FAILED' THEN 1 ELSE 0 END) AS failed,
                    SUM(CASE WHEN status='CANCELLED' THEN 1 ELSE 0 END) AS cancelled,
                    COUNT(*) AS total
                    FROM workflow_agent_executions WHERE {base}""",
                (stamp, stamp, stamp, stamp, stamp, stamp, *args),
            ).fetchone()
            paused_rows = c.execute(
                """SELECT e.id,e.task_id,e.workflow_run_id,e.stage_key,e.profile_key,
                          e.created_at,e.dispatch_priority,e.dispatch_paused_at,
                          e.dispatch_paused_by,e.dispatch_pause_reason,t.title AS task_title
                   FROM workflow_agent_executions e
                   LEFT JOIN tasks t ON t.id=e.task_id
                   WHERE e.tenant_id=? AND e.project_id=? AND e.status='PLANNED'
                     AND e.worker_outcome IS NULL AND e.dispatch_paused_at IS NOT NULL
                     AND e.worker_id IS NULL AND e.lease_token IS NULL
                     AND e.lease_expires_at IS NULL
                   ORDER BY e.dispatch_priority DESC,e.dispatch_paused_at,e.id LIMIT ?""",
                (tenant_id, project_id, limit),
            ).fetchall()
            alert_rows = c.execute(
                """SELECT id,task_id,workflow_run_id,worker_id,lease_expires_at,
                          heartbeat_at,worker_started_at,timeout_seconds,created_at,
                          dispatch_paused_at,available_at
                   FROM workflow_agent_executions
                   WHERE tenant_id=? AND project_id=? AND status='PLANNED'
                     AND worker_outcome IS NULL
                     AND ((worker_id IS NOT NULL AND lease_expires_at IS NOT NULL)
                       OR (worker_id IS NULL AND dispatch_paused_at IS NULL
                           AND (available_at IS NULL OR available_at<=?)))
                   ORDER BY created_at,id LIMIT 500""",
                (tenant_id, project_id, stamp),
            ).fetchall()
            def _parse_queue_time(value):
                if not value:
                    return None
                try:
                    parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
                    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
                except (TypeError, ValueError):
                    return None
            now_dt = _parse_queue_time(stamp)
            def _threshold(name, default, minimum=30, maximum=86400):
                try:
                    value = int(os.getenv(name, str(default)))
                except ValueError:
                    value = default
                return max(minimum, min(value, maximum))
            heartbeat_stale_seconds = _threshold("DAEP_WORKER_HEARTBEAT_STALE_SECONDS", 180)
            queue_alert_seconds = _threshold("DAEP_WORKFLOW_QUEUE_ALERT_SECONDS", 900)
            alerts = []
            for item in alert_rows:
                started = _parse_queue_time(item["worker_started_at"])
                heartbeat = _parse_queue_time(item["heartbeat_at"])
                lease_expiry = _parse_queue_time(item["lease_expires_at"])
                created = _parse_queue_time(item["created_at"])
                common = {
                    "execution_id": item["id"], "task_id": item["task_id"],
                    "workflow_run_id": item["workflow_run_id"],
                    "worker_id": item["worker_id"], "detected_at": stamp,
                }
                if item["worker_id"] and lease_expiry and lease_expiry <= now_dt:
                    alerts.append({**common, "type": "LEASE_EXPIRED", "severity": "HIGH",
                                   "deadline_at": item["lease_expires_at"],
                                   "message": "Worker 租约已过期，执行尚未回报结果"})
                if item["worker_id"] and started and now_dt >= started + timedelta(seconds=int(item["timeout_seconds"] or 0)):
                    deadline = started + timedelta(seconds=int(item["timeout_seconds"] or 0))
                    alerts.append({**common, "type": "EXECUTION_TIMEOUT", "severity": "HIGH",
                                   "deadline_at": deadline.isoformat(),
                                   "message": "执行已超过配置的超时时间，需检查 Worker 与运行时"})
                if item["worker_id"] and lease_expiry and lease_expiry > now_dt and heartbeat and now_dt >= heartbeat + timedelta(seconds=heartbeat_stale_seconds):
                    deadline = heartbeat + timedelta(seconds=heartbeat_stale_seconds)
                    alerts.append({**common, "type": "HEARTBEAT_STALE", "severity": "MEDIUM",
                                   "deadline_at": deadline.isoformat(),
                                   "message": "Worker 心跳超过阈值未更新；心跳异常不等同于进程已退出"})
                if not item["worker_id"] and not item["dispatch_paused_at"] and created and now_dt >= created + timedelta(seconds=queue_alert_seconds):
                    deadline = created + timedelta(seconds=queue_alert_seconds)
                    alerts.append({**common, "type": "QUEUE_WAIT_LONG", "severity": "MEDIUM",
                                   "deadline_at": deadline.isoformat(),
                                   "message": "执行在可领取队列中等待时间过长"})
            alert_order = {"HIGH": 0, "MEDIUM": 1}
            alerts.sort(key=lambda item: (alert_order.get(item["severity"], 9), item["deadline_at"]))
            alert_counts = {
                key: sum(1 for item in alerts if item["type"] == key)
                for key in ("LEASE_EXPIRED", "EXECUTION_TIMEOUT", "HEARTBEAT_STALE", "QUEUE_WAIT_LONG")
            }
            worker_rows = c.execute(
                """SELECT worker_id,COUNT(*) AS active_executions,
                          MAX(heartbeat_at) AS last_heartbeat,
                          MIN(lease_expires_at) AS nearest_lease_expiry
                   FROM workflow_agent_executions
                   WHERE tenant_id=? AND project_id=? AND status='PLANNED'
                     AND worker_outcome IS NULL AND worker_id IS NOT NULL
                     AND lease_expires_at>?
                   GROUP BY worker_id ORDER BY worker_id""",
                (tenant_id, project_id, stamp),
            ).fetchall()
            queued_rows = c.execute(
                """SELECT e.id,e.task_id,e.workflow_run_id,e.stage_key,e.profile_key,
                          e.created_at,e.available_at,e.attempt_count,e.max_retries,
                          e.dispatch_priority,t.title AS task_title
                   FROM workflow_agent_executions e
                   LEFT JOIN tasks t ON t.id=e.task_id
                   WHERE e.tenant_id=? AND e.project_id=? AND e.status='PLANNED'
                     AND e.worker_outcome IS NULL
                     AND e.dispatch_paused_at IS NULL
                     AND e.worker_id IS NULL
                     AND (e.lease_expires_at IS NULL OR e.lease_expires_at<=?)
                     AND (e.available_at IS NULL OR e.available_at<=?)
                   ORDER BY e.dispatch_priority DESC,e.created_at,e.id LIMIT ?""",
                (tenant_id, project_id, stamp, stamp, limit),
            ).fetchall()
            def count(name):
                return int(counts[name] or 0)
            return {
                "project_id": project_id,
                "as_of": stamp,
                "summary": {
                    "queued": count("queued"), "leased": count("leased"),
                    "delayed": count("delayed"), "expired": count("expired"),
                    "paused": count("paused"), "failed": count("failed"), "cancelled": count("cancelled"),
                    "total": count("total"),
                    "active_workers": len(worker_rows),
                },
                "worker_max_concurrency": _threshold("DAEP_WORKER_MAX_CONCURRENCY", 5, 1, 100),
                "alert_summary": {**alert_counts, "total": len(alerts)},
                "alerts": alerts[:100],
                "workers": [dict(row) for row in worker_rows],
                "queued_items": [dict(row) for row in queued_rows],
                "paused_items": [dict(row) for row in paused_rows],
                "queued_items_limit": limit,
            }

    @app.get("/api/v1/projects/{project_id}/workflow-alerts")
    def list_workflow_alerts(
        project_id: str,
        alert_type: str | None = None,
        severity: str | None = None,
        limit: int = 100,
        offset: int = 0,
        authorization: str = Header(None),
    ):
        """Read-only correlated alert feed. Alerts are derived from current operational state."""
        current = _member_actor(authorization)
        if limit < 1 or limit > 200:
            raise HTTPException(422, "limit must be between 1 and 200")
        if offset < 0:
            raise HTTPException(422, "offset must be non-negative")
        if severity is not None and severity not in ("HIGH", "MEDIUM", "LOW"):
            raise HTTPException(422, "severity must be HIGH, MEDIUM, or LOW")
        if alert_type is not None and (not alert_type.strip() or len(alert_type) > 80):
            raise HTTPException(422, "alert_type is invalid")

        queue = get_workflow_agent_execution_queue(
            project_id, limit=50, authorization=authorization
        )
        recovery = list_workflow_agent_execution_recovery(
            project_id, limit=100, authorization=authorization
        )
        workers = list_workflow_workers(project_id, authorization=authorization)
        alerts = []
        for item in queue["alerts"]:
            alerts.append({
                "id": f"execution:{item['execution_id']}:{item['type']}",
                "type": item["type"], "severity": item["severity"],
                "source": "EXECUTION_QUEUE", "message": item["message"],
                "detected_at": item["detected_at"], "deadline_at": item.get("deadline_at"),
                "worker_id": item.get("worker_id"), "execution_id": item["execution_id"],
                "workflow_run_id": item["workflow_run_id"], "task_id": item["task_id"],
                "requires_human_review": True,
            })
        for item in recovery["items"]:
            alerts.append({
                "id": f"execution:{item['id']}:LEASE_RECOVERY_REQUIRED",
                "type": "LEASE_RECOVERY_REQUIRED", "severity": "HIGH",
                "source": "LEASE_RECOVERY", "message": "租约已过期，等待负责人确认旧 Runtime 已停止",
                "detected_at": item.get("lease_recovery_detected_at") or recovery["as_of"],
                "deadline_at": item.get("lease_expires_at"), "worker_id": item.get("worker_id"),
                "execution_id": item["id"], "workflow_run_id": item["workflow_run_id"],
                "task_id": item["task_id"], "requires_human_review": True,
            })
        for worker in workers["items"]:
            if worker.get("health") == "STALE":
                alerts.append({
                    "id": f"worker:{worker['id']}:HEARTBEAT_STALE",
                    "type": "WORKER_HEARTBEAT_STALE", "severity": "MEDIUM",
                    "source": "WORKER_HEALTH",
                    "message": "Worker 实例心跳超过阈值；这不能证明外部 Runtime 进程已停止",
                    "detected_at": workers["as_of"], "deadline_at": worker.get("last_seen_at"),
                    "worker_id": worker["id"], "execution_id": None,
                    "workflow_run_id": None, "task_id": None,
                    "requires_human_review": True,
                })

        priority = {"HIGH": 0, "MEDIUM": 1, "LOW": 2}
        alerts.sort(key=lambda item: (
            priority.get(item["severity"], 9), item.get("detected_at") or "", item["id"]
        ))
        if alert_type:
            alerts = [item for item in alerts if item["type"] == alert_type]
        if severity:
            alerts = [item for item in alerts if item["severity"] == severity]
        total = len(alerts)
        counts = {}
        for item in alerts:
            counts[item["type"]] = counts.get(item["type"], 0) + 1
        items = alerts[offset:offset + limit]
        return {
            "project_id": project_id, "as_of": queue["as_of"],
            "items": items, "total": total, "limit": limit, "offset": offset,
            "has_more": offset + len(items) < total, "counts_by_type": counts,
            "read_only": True, "persisted": False, "runtime_health": "UNKNOWN",
            "safety_note": (
                "告警由当前队列、租约恢复和 Worker 实例心跳状态实时推导，不是持久化事件；"
                "Worker 心跳、执行租约均不能证明外部 Agent Runtime 进程健康或已停止。"
                "查询不会自动重试、撤销凭证、恢复租约或推进 Workflow。"
            ),
        }

    @app.post("/api/v1/projects/{project_id}/workflow-agent-executions/{execution_id}/dispatch-control")
    def control_workflow_agent_execution_dispatch(
        project_id: str, execution_id: str, payload: dict = Body(default={}),
        authorization: str = Header(None),
    ):
        """Human dispatch controls; never interrupt an already leased Worker."""
        current = _member_actor(authorization)
        action = str(payload.get("action") or "").strip().upper()
        reason = str(payload.get("reason") or "").strip()
        priority = payload.get("priority")
        if action not in ("PAUSE", "RESUME", "SET_PRIORITY"):
            raise HTTPException(422, "action must be PAUSE, RESUME, or SET_PRIORITY")
        if action == "PAUSE" and (not reason or len(reason) > 500):
            raise HTTPException(422, "reason is required for PAUSE and must be at most 500 characters")
        if action == "SET_PRIORITY" and (
            not isinstance(priority, int) or isinstance(priority, bool) or not -100 <= priority <= 100
        ):
            raise HTTPException(422, "priority must be an integer between -100 and 100")
        with conn() as c:
            project = _project_context(c, project_id, current)
            is_platform_admin = current.get("role") == "admin" and current.get("tenant_id") == "tenant-default"
            if not is_platform_admin:
                membership = c.execute(
                    "SELECT role FROM project_members WHERE project_id=? AND member_id=?",
                    (project_id, current["id"]),
                ).fetchone()
                if not membership or membership["role"] not in ("owner", "manager", "reviewer"):
                    raise HTTPException(403, "Reviewer role required")
            from app.workflow.stores.agent_execution import update_execution_dispatch_control
            try:
                result = update_execution_dispatch_control(
                    c, tenant_id=project["tenant_id"], project_id=project_id,
                    execution_id=execution_id, actor_member_id=current["id"],
                    action=action, timestamp=_stamp(),
                    reason=reason if action == "PAUSE" else None,
                    priority=priority if action == "SET_PRIORITY" else None,
                )
            except ValueError as exc:
                message = str(exc)
                status_code = 404 if "not found" in message.lower() else 409
                raise HTTPException(status_code, message)
            if result is None:
                raise HTTPException(404, "Execution not found")
            return result

    @app.get("/api/v1/projects/{project_id}/workflow-agent-executions/interventions")
    def list_workflow_agent_execution_interventions(
        project_id: str,
        category: Optional[str] = None,
        task_id: Optional[str] = None,
        stage_key: Optional[str] = None,
        limit: int = 50,
        offset: int = 0,
        authorization: str = Header(None),
    ):
        """Aggregate only actionable failures in active, non-superseded Workflow Runs."""
        current = _member_actor(authorization)
        if limit < 1 or limit > 100:
            raise HTTPException(422, "limit must be between 1 and 100")
        if offset < 0:
            raise HTTPException(422, "offset must be non-negative")
        if category is not None and category not in ("RETRY_BUDGET_EXHAUSTED", "REJECTED_ARTIFACTS"):
            raise HTTPException(422, "Unsupported intervention category")
        if task_id is not None and len(task_id) > 160:
            raise HTTPException(422, "task_id is too long")
        if stage_key is not None and len(stage_key) > 120:
            raise HTTPException(422, "stage_key is too long")

        with conn() as c:
            project = _project_context(c, project_id, current)
            is_platform_admin = (
                current.get("role") == "admin"
                and current.get("tenant_id") == "tenant-default"
            )
            if not is_platform_admin:
                membership = c.execute(
                    "SELECT role FROM project_members WHERE project_id=? AND member_id=?",
                    (project_id, current["id"]),
                ).fetchone()
                if not membership or membership["role"] not in ("owner", "manager", "reviewer"):
                    raise HTTPException(403, "Reviewer role required")

            clauses = [
                "e.tenant_id=?", "e.project_id=?", "wr.status='ACTIVE'",
                "e.superseded_by_execution_id IS NULL",
                "COALESCE(e.intervention_status,'OPEN') <> 'RESOLVED'",
                """((e.worker_outcome='FAILED' AND e.attempt_count>e.max_retries)
                    OR EXISTS (
                        SELECT 1 FROM workflow_agent_execution_artifacts ra
                        WHERE ra.tenant_id=e.tenant_id AND ra.execution_id=e.id
                          AND ra.review_status='REJECTED'
                    ))""",
            ]
            args = [project["tenant_id"], project_id]
            if task_id:
                clauses.append("e.task_id=?")
                args.append(task_id)
            if stage_key:
                clauses.append("e.stage_key=?")
                args.append(stage_key)
            where = " AND ".join(clauses)
            rows = c.execute(
                f"""SELECT e.id,e.tenant_id,e.project_id,e.task_id,e.workflow_run_id,
                           e.stage_key,e.status,e.worker_outcome,e.attempt_count,e.max_retries,
                           e.available_at,e.failure_code,e.failure_message,e.worker_result_json,
                           e.retry_of_execution_id,e.created_at,e.updated_at,e.worker_finished_at,
                           e.assigned_to_member_id,e.assigned_by_member_id,e.assigned_at,
                           e.intervention_status,e.intervention_acknowledged_at,
                           e.intervention_resolved_at,e.intervention_resolution_note,
                            e.intervention_verification_evidence,
                            e.intervention_root_cause_category,e.intervention_root_cause_note,
                           e.intervention_corrective_action,e.intervention_feedback_stage_key,
                           assignee.name AS assignee_name,
                           t.title AS task_title,r.id AS requirement_id,r.title AS requirement_title,
                           wr.current_stage_key,wr.updated_at AS run_updated_at
                    FROM workflow_agent_executions e
                    JOIN workflow_runs wr ON wr.id=e.workflow_run_id
                      AND wr.tenant_id=e.tenant_id AND wr.project_id=e.project_id
                      AND wr.task_id=e.task_id
                    JOIN tasks t ON t.id=e.task_id
                    JOIN requirements r ON r.id=t.requirement_id AND r.project_id=e.project_id
                    LEFT JOIN members assignee ON assignee.id=e.assigned_to_member_id
                      AND assignee.tenant_id=e.tenant_id
                    WHERE {where}
                      AND wr.id=(
                        SELECT active_run.id FROM workflow_runs active_run
                        WHERE active_run.tenant_id=e.tenant_id
                          AND active_run.project_id=e.project_id
                          AND active_run.task_id=e.task_id
                          AND active_run.status='ACTIVE'
                        ORDER BY active_run.started_at DESC,active_run.id DESC LIMIT 1
                      )
                    ORDER BY e.updated_at DESC,e.id DESC""",
                tuple(args),
            ).fetchall()

            items = []
            for row in rows:
                artifacts = c.execute(
                    """SELECT id,artifact_key,artifact_type,title,uri,commit_sha,
                              review_status,review_comment,reviewed_by_member_id,reviewed_at,created_at
                       FROM workflow_agent_execution_artifacts
                       WHERE tenant_id=? AND execution_id=? AND review_status='REJECTED'
                       ORDER BY created_at,id""",
                    (project["tenant_id"], row["id"]),
                ).fetchall()
                reasons = []
                if row["worker_outcome"] == "FAILED" and row["attempt_count"] > row["max_retries"]:
                    reasons.append("RETRY_BUDGET_EXHAUSTED")
                if artifacts:
                    reasons.append("REJECTED_ARTIFACTS")
                if category and category not in reasons:
                    continue
                try:
                    worker_result = json.loads(row["worker_result_json"] or "{}")
                except (TypeError, ValueError):
                    worker_result = {}
                intervention_since = None
                if artifacts:
                    rejected_since = c.execute(
                        """SELECT MIN(reviewed_at) AS reviewed_at
                           FROM workflow_agent_execution_artifacts
                           WHERE tenant_id=? AND execution_id=? AND review_status='REJECTED'""",
                        (project["tenant_id"], row["id"]),
                    ).fetchone()
                    intervention_since = rejected_since["reviewed_at"] if rejected_since else None
                intervention_since = intervention_since or row["worker_finished_at"] or row["updated_at"] or row["created_at"]
                try:
                    since_dt = datetime.fromisoformat(str(intervention_since).replace("Z", "+00:00"))
                    if since_dt.tzinfo is None:
                        since_dt = since_dt.replace(tzinfo=timezone.utc)
                    age_hours = max(0, int((datetime.now(timezone.utc) - since_dt).total_seconds() // 3600))
                except (TypeError, ValueError):
                    age_hours = 0
                items.append({
                    "execution_id": row["id"],
                    "tenant_id": row["tenant_id"],
                    "project_id": row["project_id"],
                    "task_id": row["task_id"],
                    "task_title": row["task_title"],
                    "requirement_id": row["requirement_id"],
                    "requirement_title": row["requirement_title"],
                    "workflow_run_id": row["workflow_run_id"],
                    "current_stage_key": row["current_stage_key"],
                    "stage_key": row["stage_key"],
                    "execution_status": row["status"],
                    "categories": reasons,
                    "attempt_count": row["attempt_count"],
                    "max_retries": row["max_retries"],
                    "failure_code": row["failure_code"],
                    "failure_message": row["failure_message"],
                    "worker_summary": worker_result.get("summary", ""),
                    "retry_of_execution_id": row["retry_of_execution_id"],
                    "available_at": row["available_at"],
                    "created_at": row["created_at"],
                    "updated_at": row["updated_at"],
                    "run_updated_at": row["run_updated_at"],
                    "intervention_since": intervention_since,
                    "age_hours": age_hours,
                    "assigned_to_member_id": row["assigned_to_member_id"],
                    "assigned_by_member_id": row["assigned_by_member_id"],
                    "assigned_at": row["assigned_at"],
                    "assignee_name": row["assignee_name"],
                    "processing_status": "ASSIGNED" if row["assigned_to_member_id"] else "UNASSIGNED",
                    "intervention_status": row["intervention_status"] or "OPEN",
                    "intervention_acknowledged_at": row["intervention_acknowledged_at"],
                    "intervention_resolved_at": row["intervention_resolved_at"],
                    "intervention_resolution_note": row["intervention_resolution_note"],
                    "intervention_verification_evidence": row["intervention_verification_evidence"],
                    "intervention_root_cause_category": row["intervention_root_cause_category"],
                    "intervention_root_cause_note": row["intervention_root_cause_note"],
                    "intervention_corrective_action": row["intervention_corrective_action"],
                    "intervention_feedback_stage_key": row["intervention_feedback_stage_key"],
                    "rejected_artifacts": [dict(item) for item in artifacts],
                })
            total = len(items)
            page = items[offset:offset + limit]
            return {
                "project_id": project_id,
                "items": page,
                "total": total,
                "limit": limit,
                "offset": offset,
                "has_more": offset + len(page) < total,
            }

    @app.get("/api/v1/projects/{project_id}/workflow-agent-executions/intervention-assignees")
    def list_workflow_intervention_assignees(project_id: str, authorization: str = Header(None)):
        current = _member_actor(authorization)
        with conn() as c:
            project = _project_context(c, project_id, current)
            is_platform_admin = current.get("role") == "admin" and current.get("tenant_id") == "tenant-default"
            if not is_platform_admin:
                membership = c.execute(
                    "SELECT role FROM project_members WHERE project_id=? AND member_id=?",
                    (project_id, current["id"]),
                ).fetchone()
                if not membership or membership["role"] not in ("owner", "manager", "reviewer"):
                    raise HTTPException(403, "Reviewer role required")
            rows = c.execute(
                """SELECT m.id,m.name,pm.role FROM project_members pm
                   JOIN members m ON m.id=pm.member_id AND m.tenant_id=?
                   WHERE pm.project_id=? AND pm.role IN ('owner','manager','reviewer')
                   ORDER BY CASE pm.role WHEN 'owner' THEN 0 WHEN 'manager' THEN 1 ELSE 2 END,
                            m.name,m.id""",
                (project["tenant_id"], project_id),
            ).fetchall()
            return {"items": [dict(row) for row in rows]}

    @app.post("/api/v1/projects/{project_id}/workflow-agent-executions/{execution_id}/assignment")
    def assign_workflow_intervention_owner(
        project_id: str, execution_id: str, payload: dict = Body(default={}),
        authorization: str = Header(None),
    ):
        current = _member_actor(authorization)
        assigned_to = payload.get("assigned_to_member_id")
        if assigned_to is not None:
            assigned_to = str(assigned_to).strip()
            if not assigned_to or len(assigned_to) > 160:
                raise HTTPException(422, "assigned_to_member_id must be a valid member ID or null")
        with conn() as c:
            project = _project_context(c, project_id, current)
            is_platform_admin = current.get("role") == "admin" and current.get("tenant_id") == "tenant-default"
            if not is_platform_admin:
                membership = c.execute(
                    "SELECT role FROM project_members WHERE project_id=? AND member_id=?",
                    (project_id, current["id"]),
                ).fetchone()
                if not membership or membership["role"] not in ("owner", "manager", "reviewer"):
                    raise HTTPException(403, "Reviewer role required")
            execution = c.execute(
                """SELECT e.id,e.tenant_id,e.task_id,e.workflow_run_id,e.assigned_to_member_id,
                          e.worker_outcome,e.attempt_count,e.max_retries,e.superseded_by_execution_id
                   FROM workflow_agent_executions e
                   JOIN workflow_runs wr ON wr.id=e.workflow_run_id
                     AND wr.tenant_id=e.tenant_id AND wr.project_id=e.project_id
                     AND wr.task_id=e.task_id AND wr.status='ACTIVE'
                   WHERE e.id=? AND e.tenant_id=? AND e.project_id=?
                     AND e.superseded_by_execution_id IS NULL
                     AND ((e.worker_outcome='FAILED' AND e.attempt_count>e.max_retries)
                       OR EXISTS (SELECT 1 FROM workflow_agent_execution_artifacts a
                                  WHERE a.tenant_id=e.tenant_id AND a.execution_id=e.id
                                    AND a.review_status='REJECTED'))
                   AND wr.id=(SELECT ar.id FROM workflow_runs ar
                     WHERE ar.tenant_id=e.tenant_id AND ar.project_id=e.project_id
                       AND ar.task_id=e.task_id AND ar.status='ACTIVE'
                     ORDER BY ar.started_at DESC,ar.id DESC LIMIT 1)""",
                (execution_id, project["tenant_id"], project_id),
            ).fetchone()
            if not execution:
                raise HTTPException(404, "Active intervention not found")
            if assigned_to:
                target = c.execute(
                    """SELECT m.id,m.name,pm.role FROM members m
                       JOIN project_members pm ON pm.member_id=m.id AND pm.project_id=?
                       WHERE m.id=? AND m.tenant_id=?
                         AND pm.role IN ('owner','manager','reviewer')""",
                    (project_id, assigned_to, project["tenant_id"]),
                ).fetchone()
                if not target:
                    raise HTTPException(422, "Assignee must be an eligible project owner, manager, or reviewer")
                assignee_name = target["name"]
            else:
                assignee_name = None
            stamp = _stamp()
            previous = execution["assigned_to_member_id"]
            c.execute(
                """UPDATE workflow_agent_executions
                   SET assigned_to_member_id=?,assigned_by_member_id=?,assigned_at=?,updated_at=?
                   WHERE id=? AND tenant_id=? AND project_id=?""",
                (assigned_to, current["id"], stamp, stamp, execution_id, project["tenant_id"], project_id),
            )
            event_id = "wfaevt_" + uuid.uuid4().hex
            c.execute(
                """INSERT INTO workflow_agent_execution_events
                   (id,execution_id,tenant_id,event_type,actor_member_id,payload_json,created_at)
                   VALUES(?,?,?,?,?,?,?)""",
                (event_id, execution_id, project["tenant_id"],
                 "workflow.agent_execution.intervention_assigned" if assigned_to else "workflow.agent_execution.intervention_unassigned",
                 current["id"], json.dumps({"previous_assignee_member_id": previous,
                     "assigned_to_member_id": assigned_to, "reason": str(payload.get("reason") or "").strip()[:1000]},
                     sort_keys=True, separators=(",", ":")), stamp),
            )
            if assigned_to and enqueue_notification:
                task = c.execute("SELECT title FROM tasks WHERE id=?", (execution["task_id"],)).fetchone()
                enqueue_notification(
                    c, assigned_to, project["tenant_id"], execution["task_id"], project_id,
                    "WORKFLOW_AGENT_INTERVENTION_ASSIGNED", "你已被指派处理 Workflow 异常",
                    f"任务「{task['title'] if task else execution['task_id']}」有一项 Agent 执行异常已指派给你，请进入 Workflow 执行中心处理。",
                    "HIGH", idempotency_key=f"workflow-agent-intervention-assigned:{event_id}",
                )
        return {"execution_id": execution_id, "assigned_to_member_id": assigned_to,
                "assignee_name": assignee_name, "assigned_by_member_id": current["id"],
                "assigned_at": stamp, "processing_status": "ASSIGNED" if assigned_to else "UNASSIGNED"}


    @app.post("/api/v1/projects/{project_id}/workflow-agent-executions/{execution_id}/intervention-lifecycle")
    def update_workflow_intervention_lifecycle(
        project_id: str, execution_id: str, payload: dict = Body(default={}),
        authorization: str = Header(None),
    ):
        """Record human acknowledgement or resolution of an intervention."""
        current = _member_actor(authorization)
        status = str(payload.get("status") or "").strip().upper()
        note = str(payload.get("note") or "").strip()
        verification_evidence = str(payload.get("verification_evidence") or "").strip()
        root_cause_category = str(payload.get("root_cause_category") or "").strip().upper()
        root_cause_note = str(payload.get("root_cause_note") or "").strip()
        corrective_action = str(payload.get("corrective_action") or "").strip()
        feedback_stage_key = str(payload.get("feedback_stage_key") or "").strip()
        allowed_root_causes = {
            "REQUIREMENT", "DESIGN", "DEVELOPMENT", "TESTING",
            "DEPLOYMENT", "ENVIRONMENT", "AGENT_RUNTIME", "PROCESS", "OTHER",
        }
        if status not in ("IN_PROGRESS", "RESOLVED"):
            raise HTTPException(422, "status must be IN_PROGRESS or RESOLVED")
        if status == "RESOLVED":
            if not note or not corrective_action or not root_cause_note or not verification_evidence:
                raise HTTPException(422, "Resolution note, root cause, corrective action and verification evidence are required")
            if root_cause_category not in allowed_root_causes:
                raise HTTPException(422, "A valid root cause category is required")
        if any(len(value) > 2000 for value in (note, root_cause_note, corrective_action, verification_evidence)):
            raise HTTPException(422, "Resolution fields must be at most 2000 characters")
        if len(feedback_stage_key) > 120:
            raise HTTPException(422, "feedback_stage_key must be at most 120 characters")
        stamp = _stamp()
        with conn() as c:
            project = _project_context(c, project_id, current)
            is_platform_admin = current.get("role") == "admin" and current.get("tenant_id") == "tenant-default"
            if not is_platform_admin:
                membership = c.execute(
                    "SELECT role FROM project_members WHERE project_id=? AND member_id=?",
                    (project_id, current["id"]),
                ).fetchone()
                if not membership or membership["role"] not in ("owner", "manager", "reviewer"):
                    raise HTTPException(403, "Reviewer role required")
            execution = c.execute(
                """SELECT id,task_id,workflow_run_id,assigned_to_member_id,intervention_status
                   FROM workflow_agent_executions
                   WHERE id=? AND tenant_id=? AND project_id=?
                     AND superseded_by_execution_id IS NULL
                     AND ((worker_outcome='FAILED' AND attempt_count>max_retries)
                       OR EXISTS (SELECT 1 FROM workflow_agent_execution_artifacts a
                                  WHERE a.tenant_id=workflow_agent_executions.tenant_id
                                    AND a.execution_id=workflow_agent_executions.id
                                    AND a.review_status='REJECTED'))""",
                (execution_id, project["tenant_id"], project_id),
            ).fetchone()
            if not execution:
                raise HTTPException(404, "Active intervention not found")
            if execution["intervention_status"] == "RESOLVED":
                raise HTTPException(409, "Intervention is already resolved")
            if execution["assigned_to_member_id"] and execution["assigned_to_member_id"] != current["id"] and not is_platform_admin:
                raise HTTPException(403, "Only the assigned owner or a project manager/reviewer may update this intervention")
            acknowledged_at = stamp if status == "IN_PROGRESS" else None
            resolved_at = stamp if status == "RESOLVED" else None
            c.execute(
                """UPDATE workflow_agent_executions
                   SET intervention_status=?, 
                       intervention_acknowledged_at=COALESCE(intervention_acknowledged_at,?),
                       intervention_resolved_at=?,
                       intervention_resolution_note=CASE WHEN ?='RESOLVED' THEN ? ELSE intervention_resolution_note END,
                       intervention_verification_evidence=CASE WHEN ?='RESOLVED' THEN ? ELSE intervention_verification_evidence END,
                       intervention_root_cause_category=CASE WHEN ?='RESOLVED' THEN ? ELSE intervention_root_cause_category END,
                       intervention_root_cause_note=CASE WHEN ?='RESOLVED' THEN ? ELSE intervention_root_cause_note END,
                       intervention_corrective_action=CASE WHEN ?='RESOLVED' THEN ? ELSE intervention_corrective_action END,
                       intervention_feedback_stage_key=CASE WHEN ?='RESOLVED' THEN ? ELSE intervention_feedback_stage_key END,
                       updated_at=?
                   WHERE id=? AND tenant_id=? AND project_id=?""",
                (status, acknowledged_at, resolved_at, status, note or None,
                 status, verification_evidence or None,
                 status, root_cause_category or None, status, root_cause_note or None,
                 status, corrective_action or None, status, feedback_stage_key or None, stamp,
                 execution_id, project["tenant_id"], project_id),
            )
            event_id = "wfaevt_" + uuid.uuid4().hex
            event_type = ("workflow.agent_execution.intervention_acknowledged"
                          if status == "IN_PROGRESS"
                          else "workflow.agent_execution.intervention_resolved")
            c.execute(
                """INSERT INTO workflow_agent_execution_events
                   (id,execution_id,tenant_id,event_type,actor_member_id,payload_json,created_at)
                   VALUES(?,?,?,?,?,?,?)""",
                (event_id, execution_id, project["tenant_id"], event_type, current["id"],
                 json.dumps({
                     "status": status, "note": note,
                     "verification_evidence": verification_evidence or None,
                     "root_cause_category": root_cause_category or None,
                     "root_cause_note": root_cause_note or None,
                     "corrective_action": corrective_action or None,
                     "feedback_stage_key": feedback_stage_key or None,
                 }, sort_keys=True, separators=(",", ":")), stamp),
            )
            feedback_item_id = None
            if status == "RESOLVED" and feedback_stage_key:
                if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,119}", feedback_stage_key):
                    raise HTTPException(422, "feedback_stage_key must be a safe stage identifier")
                task = c.execute(
                    """SELECT t.requirement_id FROM tasks t
                       JOIN requirements r ON r.id=t.requirement_id
                       WHERE t.id=? AND r.project_id=?""",
                    (execution["task_id"], project_id),
                ).fetchone()
                if not task:
                    raise HTTPException(409, "Feedback source Task or Requirement is unavailable")
                feedback_item_id = "sdlc_feedback_" + uuid.uuid4().hex
                c.execute(
                    """INSERT INTO workflow_sdlc_feedback_items
                       (id,tenant_id,project_id,requirement_id,task_id,workflow_run_id,
                        execution_id,feedback_stage_key,root_cause_category,root_cause_note,
                        corrective_action,status,created_by_member_id,created_at,updated_at)
                       VALUES(?,?,?,?,?,?,?,?,?,?,?,'OPEN',?,?,?)
                       ON CONFLICT (execution_id) DO NOTHING""",
                    (feedback_item_id, project["tenant_id"], project_id, task["requirement_id"],
                     execution["task_id"], execution["workflow_run_id"], execution_id,
                     feedback_stage_key, root_cause_category, root_cause_note,
                     corrective_action, current["id"], stamp, stamp),
                )
                feedback = c.execute(
                    "SELECT id FROM workflow_sdlc_feedback_items WHERE execution_id=? AND tenant_id=?",
                    (execution_id, project["tenant_id"]),
                ).fetchone()
                feedback_item_id = feedback["id"] if feedback else None
                c.execute(
                    """INSERT INTO workflow_agent_execution_events
                       (id,execution_id,tenant_id,event_type,actor_member_id,payload_json,created_at)
                       VALUES(?,?,?,?,?,?,?)""",
                    ("wfaevt_" + uuid.uuid4().hex, execution_id, project["tenant_id"],
                     "workflow.agent_execution.sdlc_feedback_created", current["id"],
                     json.dumps({"feedback_item_id": feedback_item_id,
                                 "feedback_stage_key": feedback_stage_key,
                                 "requirement_id": task["requirement_id"]},
                                sort_keys=True, separators=(",", ":")), stamp),
                )
        return {"execution_id": execution_id, "intervention_status": status,
                "acknowledged_at": acknowledged_at or stamp if status == "IN_PROGRESS" else None,
                "resolved_at": resolved_at, "resolution_note": note or None,
                "verification_evidence": verification_evidence or None,
                "root_cause_category": root_cause_category or None,
                "root_cause_note": root_cause_note or None,
                "corrective_action": corrective_action or None,
                "feedback_stage_key": feedback_stage_key or None,
                "feedback_item_id": feedback_item_id}

    @app.get("/api/v1/projects/{project_id}/workflow-feedback-items")
    def list_workflow_feedback_items(project_id: str, status: str = "", authorization: str = Header(None)):
        current = _member_actor(authorization)
        normalized_status = status.strip().upper()
        if normalized_status and normalized_status not in ("OPEN", "IN_PROGRESS", "DONE"):
            raise HTTPException(422, "status must be OPEN, IN_PROGRESS, or DONE")
        with conn() as c:
            project = _project_context(c, project_id, current)
            rows = c.execute(
                """SELECT f.*,r.title AS requirement_title,t.title AS task_title,
                          m.name AS assignee_name
                   FROM workflow_sdlc_feedback_items f
                   JOIN requirements r ON r.id=f.requirement_id AND r.project_id=f.project_id
                   JOIN tasks t ON t.id=f.task_id AND t.requirement_id=f.requirement_id
                   LEFT JOIN members m ON m.id=f.assigned_to_member_id AND m.tenant_id=f.tenant_id
                   WHERE f.tenant_id=? AND f.project_id=?
                     AND (?='' OR f.status=?)
                   ORDER BY CASE f.status WHEN 'OPEN' THEN 0 WHEN 'IN_PROGRESS' THEN 1 ELSE 2 END,
                            f.created_at DESC,f.id
                   LIMIT 200""",
                (project["tenant_id"], project_id, normalized_status, normalized_status),
            ).fetchall()
            return {"items": [dict(row) for row in rows], "total": len(rows)}

    @app.patch("/api/v1/projects/{project_id}/workflow-feedback-items/{item_id}")
    def update_workflow_feedback_item(project_id: str, item_id: str, payload: dict = Body(default={}),
                                      authorization: str = Header(None)):
        current = _member_actor(authorization)
        status = str(payload.get("status") or "").strip().upper()
        assigned_to = payload.get("assigned_to_member_id")
        if status not in ("OPEN", "IN_PROGRESS", "DONE"):
            raise HTTPException(422, "status must be OPEN, IN_PROGRESS, or DONE")
        if assigned_to is not None:
            assigned_to = str(assigned_to).strip() or None
        stamp = _stamp()
        with conn() as c:
            project = _project_context(c, project_id, current)
            membership = c.execute(
                "SELECT role FROM project_members WHERE project_id=? AND member_id=?",
                (project_id, current["id"]),
            ).fetchone()
            is_platform_admin = current.get("role") == "admin" and current.get("tenant_id") == "tenant-default"
            if not is_platform_admin and (not membership or membership["role"] not in ("owner", "manager", "reviewer")):
                raise HTTPException(403, "Reviewer role required")
            item = c.execute(
                "SELECT id,execution_id FROM workflow_sdlc_feedback_items WHERE id=? AND tenant_id=? AND project_id=?",
                (item_id, project["tenant_id"], project_id),
            ).fetchone()
            if not item:
                raise HTTPException(404, "SDLC feedback item not found")
            if assigned_to:
                eligible = c.execute(
                    """SELECT m.id FROM members m JOIN project_members pm
                       ON pm.member_id=m.id AND pm.project_id=?
                       WHERE m.id=? AND m.tenant_id=?
                         AND pm.role IN ('owner','manager','reviewer')""",
                    (project_id, assigned_to, project["tenant_id"]),
                ).fetchone()
                if not eligible:
                    raise HTTPException(422, "Assignee must be a project owner, manager, or reviewer")
            c.execute(
                """UPDATE workflow_sdlc_feedback_items
                   SET status=?,assigned_to_member_id=?,updated_at=?,
                       completed_at=CASE WHEN ?='DONE' THEN COALESCE(completed_at,?)
                                         WHEN ?<>'DONE' THEN NULL ELSE completed_at END
                   WHERE id=? AND tenant_id=? AND project_id=?""",
                (status, assigned_to, stamp, status, stamp, status, item_id, project["tenant_id"], project_id),
            )
            c.execute(
                """INSERT INTO workflow_agent_execution_events
                   (id,execution_id,tenant_id,event_type,actor_member_id,payload_json,created_at)
                   VALUES(?,?,?,?,?,?,?)""",
                ("wfaevt_" + uuid.uuid4().hex, item["execution_id"], project["tenant_id"],
                 "workflow.agent_execution.sdlc_feedback_updated", current["id"],
                 json.dumps({"feedback_item_id": item_id, "status": status,
                             "assigned_to_member_id": assigned_to},
                            sort_keys=True, separators=(",", ":")), stamp),
            )
            return {"id": item_id, "status": status, "assigned_to_member_id": assigned_to,
                    "updated_at": stamp, "workflow_advanced": False, "execution_created": False}

    @app.post("/api/v1/projects/{project_id}/workflow-feedback-items/{item_id}/tapd-sync")
    def queue_workflow_feedback_tapd_sync(project_id: str, item_id: str,
                                           authorization: str = Header(None)):
        current = _member_actor(authorization)
        config = TapdConfig.from_env()
        if config is None:
            raise HTTPException(503, "TAPD is not configured; set DAEP_TAPD_API_USER, DAEP_TAPD_API_PASSWORD and DAEP_TAPD_WORKSPACE_ID")
        stamp = _stamp()
        with conn() as c:
            project = _project_context(c, project_id, current)
            membership = c.execute(
                "SELECT role FROM project_members WHERE project_id=? AND member_id=?",
                (project_id, current["id"]),
            ).fetchone()
            is_platform_admin = current.get("role") == "admin" and current.get("tenant_id") == "tenant-default"
            if not is_platform_admin and (not membership or membership["role"] not in ("owner", "manager", "reviewer")):
                raise HTTPException(403, "Reviewer role required")
            item = c.execute(
                """SELECT id,execution_id,tapd_sync_status,tapd_bug_id FROM workflow_sdlc_feedback_items
                   WHERE id=? AND tenant_id=? AND project_id=?""",
                (item_id, project["tenant_id"], project_id),
            ).fetchone()
            if not item:
                raise HTTPException(404, "SDLC feedback item not found")
            if item["tapd_sync_status"] == "SYNCED":
                return {"id": item_id, "tapd_sync_status": "SYNCED", "tapd_bug_id": item["tapd_bug_id"]}
            c.execute(
                """UPDATE workflow_sdlc_feedback_items
                   SET tapd_sync_status='PENDING',tapd_next_attempt_at=?,tapd_last_error=NULL,
                       tapd_attempts=CASE WHEN tapd_sync_status='DEAD' THEN 0 ELSE tapd_attempts END,
                       updated_at=?
                   WHERE id=? AND tenant_id=? AND project_id=?""",
                (stamp, stamp, item_id, project["tenant_id"], project_id),
            )
            c.execute(
                """INSERT INTO workflow_agent_execution_events
                   (id,execution_id,tenant_id,event_type,actor_member_id,payload_json,created_at)
                   VALUES(?,?,?,?,?,?,?)""",
                ("wfaevt_" + uuid.uuid4().hex, item["execution_id"], project["tenant_id"],
                 "workflow.agent_execution.tapd_sync_queued", current["id"],
                 json.dumps({"feedback_item_id": item_id}, sort_keys=True, separators=(",", ":")), stamp),
            )
            return {"id": item_id, "tapd_sync_status": "PENDING", "queued": True}

    @app.post("/internal/v1/workflow-feedback-items/tapd/dispatch")
    def dispatch_workflow_feedback_tapd_sync(body: dict = Body(default={}),
                                             authorization: str = Header(None)):
        if require_worker is None:
            raise HTTPException(503, "Worker execution protocol is not configured")
        require_worker(authorization)
        config = TapdConfig.from_env()
        if config is None:
            raise HTTPException(503, "TAPD integration is not configured")
        limit = max(1, min(int(body.get("limit", 20)), 100))
        stamp = _stamp()
        stale_before = (datetime.fromisoformat(stamp.replace("Z", "+00:00")) -
                        timedelta(minutes=5)).isoformat()
        with conn() as c:
            candidates = c.execute(
                """SELECT id,tenant_id,project_id FROM workflow_sdlc_feedback_items
                   WHERE ((tapd_sync_status IN ('PENDING','RETRY')
                           AND (tapd_next_attempt_at IS NULL OR tapd_next_attempt_at<=?))
                       OR (tapd_sync_status='IN_PROGRESS' AND updated_at<=?))
                   ORDER BY created_at,id LIMIT ?""",
                (stamp, stale_before, limit),
            ).fetchall()
        processed = []
        for candidate in candidates:
            claimed_at = _stamp()
            with conn() as c:
                claimed = c.execute(
                    """UPDATE workflow_sdlc_feedback_items
                       SET tapd_sync_status='IN_PROGRESS',tapd_attempts=tapd_attempts+1,
                           updated_at=?
                       WHERE id=? AND tenant_id=? AND project_id=?
                         AND ((tapd_sync_status IN ('PENDING','RETRY')
                               AND (tapd_next_attempt_at IS NULL OR tapd_next_attempt_at<=?))
                           OR (tapd_sync_status='IN_PROGRESS' AND updated_at<=?))""",
                    (claimed_at, candidate["id"], candidate["tenant_id"], candidate["project_id"],
                     claimed_at, stale_before),
                )
                if not claimed.rowcount:
                    continue
                item = c.execute(
                    """SELECT f.*,r.title AS requirement_title
                       FROM workflow_sdlc_feedback_items f
                       JOIN requirements r ON r.id=f.requirement_id AND r.project_id=f.project_id
                       WHERE f.id=? AND f.tenant_id=?""",
                    (candidate["id"], candidate["tenant_id"]),
                ).fetchone()
                item = dict(item) if item else None
            if not item:
                continue
            try:
                bug_id = tapd_client_factory(config).create_feedback_bug(item)
                finished_at = _stamp()
                bug_url = f"https://www.tapd.cn/{config.workspace_id}/bug/detail/{bug_id}"
                with conn() as c:
                    c.execute(
                        """UPDATE workflow_sdlc_feedback_items
                           SET tapd_sync_status='SYNCED',tapd_bug_id=?,tapd_bug_url=?,
                               tapd_synced_at=?,tapd_next_attempt_at=NULL,tapd_last_error=NULL,
                               updated_at=? WHERE id=? AND tenant_id=?""",
                        (bug_id, bug_url, finished_at, finished_at, item["id"], item["tenant_id"]),
                    )
                    c.execute(
                        """INSERT INTO workflow_agent_execution_events
                           (id,execution_id,tenant_id,event_type,actor_member_id,payload_json,created_at)
                           VALUES(?,?,?,?,?,?,?)""",
                        ("wfaevt_" + uuid.uuid4().hex, item["execution_id"], item["tenant_id"],
                         "workflow.agent_execution.tapd_sync_succeeded", "tapd-worker",
                         json.dumps({"feedback_item_id": item["id"], "tapd_bug_id": bug_id},
                                    sort_keys=True, separators=(",", ":")), finished_at),
                    )
                processed.append({"id": item["id"], "status": "SYNCED", "tapd_bug_id": bug_id})
            except Exception as exc:
                error = str(exc)[:1000] or "TAPD synchronization failed"
                retryable = isinstance(exc, TapdApiError) and exc.retryable
                attempts = int(item.get("tapd_attempts") or 0)
                terminal = not retryable or attempts >= 8
                delay = min(3600, 30 * (2 ** min(max(0, attempts - 1), 7)))
                retry_at = (datetime.fromisoformat(_stamp().replace("Z", "+00:00")) +
                            timedelta(seconds=delay)).isoformat()
                failed_at = _stamp()
                with conn() as c:
                    c.execute(
                        """UPDATE workflow_sdlc_feedback_items
                           SET tapd_sync_status=?,tapd_last_error=?,tapd_next_attempt_at=?,updated_at=?
                           WHERE id=? AND tenant_id=?""",
                        ("DEAD" if terminal else "RETRY", error, None if terminal else retry_at,
                         failed_at, item["id"], item["tenant_id"]),
                    )
                    c.execute(
                        """INSERT INTO workflow_agent_execution_events
                           (id,execution_id,tenant_id,event_type,actor_member_id,payload_json,created_at)
                           VALUES(?,?,?,?,?,?,?)""",
                        ("wfaevt_" + uuid.uuid4().hex, item["execution_id"], item["tenant_id"],
                         "workflow.agent_execution.tapd_sync_failed", "tapd-worker",
                         json.dumps({"feedback_item_id": item["id"], "retryable": retryable,
                                     "terminal": terminal, "error": error},
                                    sort_keys=True, separators=(",", ":")), failed_at),
                    )
                processed.append({"id": item["id"], "status": "DEAD" if terminal else "RETRY",
                                  "retry_after_seconds": None if terminal else delay})
        return {"processed": processed, "count": len(processed)}

    @app.get("/api/v1/projects/{project_id}/workflow-agent-executions/intervention-metrics")
    def get_workflow_intervention_metrics(project_id: str, authorization: str = Header(None)):
        """Return live SLA metrics for the current actionable intervention queue."""
        current = _member_actor(authorization)
        with conn() as c:
            project = _project_context(c, project_id, current)
            is_platform_admin = current.get("role") == "admin" and current.get("tenant_id") == "tenant-default"
            if not is_platform_admin:
                membership = c.execute(
                    "SELECT role FROM project_members WHERE project_id=? AND member_id=?",
                    (project_id, current["id"]),
                ).fetchone()
                if not membership or membership["role"] not in ("owner", "manager", "reviewer"):
                    raise HTTPException(403, "Reviewer role required")

            items = []
            offset = 0
            while True:
                page = list_workflow_agent_execution_interventions(
                    project_id, category=None, task_id=None, stage_key=None,
                    limit=100, offset=offset, authorization=authorization,
                )
                items.extend(page["items"])
                if not page["has_more"]:
                    break
                offset += len(page["items"])

            now = datetime.now(timezone.utc)
            response_hours = []
            response_overdue = 0
            resolution_overdue = 0
            unassigned = 0
            assignee_stats = {}
            for item in items:
                age = int(item.get("age_hours") or 0)
                if age >= 72:
                    resolution_overdue += 1
                assigned_to = item.get("assigned_to_member_id")
                if not assigned_to:
                    unassigned += 1
                    if age >= 24:
                        response_overdue += 1
                    continue

                first_response = c.execute(
                    """SELECT MIN(created_at) AS created_at
                       FROM workflow_agent_execution_events
                       WHERE tenant_id=? AND execution_id=?
                         AND event_type='workflow.agent_execution.intervention_assigned'""",
                    (project["tenant_id"], item["execution_id"]),
                ).fetchone()["created_at"] or item.get("assigned_at")
                try:
                    started = datetime.fromisoformat(str(item["intervention_since"]).replace("Z", "+00:00"))
                    responded = datetime.fromisoformat(str(first_response).replace("Z", "+00:00"))
                    if started.tzinfo is None:
                        started = started.replace(tzinfo=timezone.utc)
                    if responded.tzinfo is None:
                        responded = responded.replace(tzinfo=timezone.utc)
                    elapsed = max(0.0, (responded - started).total_seconds() / 3600)
                    response_hours.append(elapsed)
                    if elapsed > 24:
                        response_overdue += 1
                except (TypeError, ValueError):
                    elapsed = None

                assignee_name = item.get("assignee_name") or assigned_to
                stats = assignee_stats.setdefault(assigned_to, {
                    "member_id": assigned_to, "member_name": assignee_name,
                    "open_count": 0, "overdue_72h_count": 0,
                })
                stats["open_count"] += 1
                if age >= 72:
                    stats["overdue_72h_count"] += 1

            resolved_rows = c.execute(
                """SELECT e.intervention_resolved_at,e.worker_finished_at,e.created_at,
                          MIN(a.reviewed_at) AS rejected_at
                   FROM workflow_agent_executions e
                   JOIN workflow_runs wr ON wr.id=e.workflow_run_id
                     AND wr.tenant_id=e.tenant_id AND wr.project_id=e.project_id
                     AND wr.task_id=e.task_id AND wr.status='ACTIVE'
                   LEFT JOIN workflow_agent_execution_artifacts a
                     ON a.tenant_id=e.tenant_id AND a.execution_id=e.id
                     AND a.review_status='REJECTED'
                   WHERE e.tenant_id=? AND e.project_id=?
                     AND e.intervention_status='RESOLVED'
                     AND e.superseded_by_execution_id IS NULL
                     AND ((e.worker_outcome='FAILED' AND e.attempt_count>e.max_retries)
                       OR a.id IS NOT NULL)
                     AND wr.id=(SELECT active_run.id FROM workflow_runs active_run
                       WHERE active_run.tenant_id=e.tenant_id
                         AND active_run.project_id=e.project_id
                         AND active_run.task_id=e.task_id AND active_run.status='ACTIVE'
                       ORDER BY active_run.started_at DESC,active_run.id DESC LIMIT 1)
                   GROUP BY e.id,e.intervention_resolved_at,e.worker_finished_at,e.created_at""",
                (project["tenant_id"], project_id),
            ).fetchall()
            resolution_hours = []
            for row in resolved_rows:
                started_value = row["rejected_at"] or row["worker_finished_at"] or row["created_at"]
                try:
                    started = datetime.fromisoformat(str(started_value).replace("Z", "+00:00"))
                    resolved = datetime.fromisoformat(str(row["intervention_resolved_at"]).replace("Z", "+00:00"))
                    if started.tzinfo is None:
                        started = started.replace(tzinfo=timezone.utc)
                    if resolved.tzinfo is None:
                        resolved = resolved.replace(tzinfo=timezone.utc)
                    resolution_hours.append(max(0.0, (resolved - started).total_seconds() / 3600))
                except (TypeError, ValueError):
                    continue

            total = len(items)
            return {
                "project_id": project_id,
                "generated_at": now.isoformat(),
                "thresholds": {"first_response_hours": 24, "resolution_hours": 72},
                "open_count": total,
                "resolved_count": len(resolved_rows),
                "average_resolution_hours": round(sum(resolution_hours) / len(resolution_hours), 1) if resolution_hours else None,
                "assigned_count": total - unassigned,
                "unassigned_count": unassigned,
                "first_response_overdue_count": response_overdue,
                "overdue_72h_count": resolution_overdue,
                "first_response_overdue_rate": round(response_overdue / total * 100, 1) if total else 0.0,
                "overdue_72h_rate": round(resolution_overdue / total * 100, 1) if total else 0.0,
                "average_first_response_hours": round(sum(response_hours) / len(response_hours), 1) if response_hours else None,
                "assignees": sorted(assignee_stats.values(), key=lambda value: (-value["overdue_72h_count"], -value["open_count"], value["member_name"])),
            }

    @app.get("/api/v1/projects/{project_id}/workflow-agent-executions/{execution_id}")
    def get_workflow_agent_execution(
        project_id: str,
        execution_id: str,
        authorization: str = Header(None),
    ):
        current = _member_actor(authorization)
        with conn() as c:
            project = _project_context(c, project_id, current)
            row = c.execute(
                """SELECT id,tenant_id,project_id,task_id,workflow_run_id,stage_key,
                          profile_key,initiated_by_member_id,idempotency_key,status,
                          timeout_seconds,max_retries,retry_delay_seconds,result_json,worker_id,lease_expires_at,heartbeat_at,attempt_count,
                           worker_outcome,worker_result_json,worker_finished_at,
                           created_at,updated_at
                   FROM workflow_agent_executions
                   WHERE tenant_id=? AND project_id=? AND id=?""",
                (project["tenant_id"], project_id, execution_id),
            ).fetchone()
            if not row:
                raise HTTPException(404, "Workflow Agent execution not found")
            return _public_execution(
                dict(row),
                list_execution_artifacts(c, tenant_id=project["tenant_id"], execution_id=execution_id),
            )

    @app.post("/api/v1/projects/{project_id}/workflow-agent-executions/{execution_id}/cancel")
    def cancel_workflow_agent_execution(
        project_id: str,
        execution_id: str,
        payload: dict = Body(default={}),
        authorization: str = Header(None),
    ):
        """Cancel one not-yet-reported execution and revoke its Worker lease."""
        current = _member_actor(authorization)
        reason = str(payload.get("reason") or "").strip()
        if not reason:
            raise HTTPException(422, "A human cancellation reason is required")
        if len(reason) > 1000:
            raise HTTPException(422, "reason must be at most 1000 characters")
        stamp = _stamp()
        with conn() as c:
            project = _project_context(c, project_id, current)
            is_platform_admin = (
                current.get("role") == "admin"
                and current.get("tenant_id") == "tenant-default"
            )
            if not is_platform_admin:
                membership = c.execute(
                    "SELECT role FROM project_members WHERE project_id=? AND member_id=?",
                    (project_id, current["id"]),
                ).fetchone()
                if not membership or membership["role"] not in ("owner", "manager", "reviewer"):
                    raise HTTPException(403, "Reviewer role required")
            execution = c.execute(
                """SELECT e.id,e.task_id,e.workflow_run_id,e.status,e.worker_outcome,e.worker_id,
                          wr.status AS run_status
                   FROM workflow_agent_executions e
                   JOIN workflow_runs wr ON wr.id=e.workflow_run_id
                     AND wr.tenant_id=e.tenant_id AND wr.project_id=e.project_id
                     AND wr.task_id=e.task_id
                   WHERE e.tenant_id=? AND e.project_id=? AND e.id=?""",
                (project["tenant_id"], project_id, execution_id),
            ).fetchone()
            if not execution:
                raise HTTPException(404, "Workflow Agent execution not found")
            if execution["run_status"] != "ACTIVE":
                raise HTTPException(409, "Workflow Run is not active")
            if execution["status"] != "PLANNED" or execution["worker_outcome"] is not None:
                raise HTTPException(409, "Only a planned execution without a reported Worker outcome can be cancelled")
            updated = c.execute(
                """UPDATE workflow_agent_executions
                   SET status='CANCELLED',worker_id=NULL,lease_token=NULL,lease_expires_at=NULL,
                       failure_code='CANCELLED_BY_MEMBER',failure_message=?,
                       worker_finished_at=?,updated_at=?
                   WHERE tenant_id=? AND project_id=? AND id=?
                     AND status='PLANNED' AND worker_outcome IS NULL""",
                (reason, stamp, stamp, project["tenant_id"], project_id, execution_id),
            )
            if updated.rowcount != 1:
                raise HTTPException(409, "Execution state changed; refresh before cancelling")
            event_id = "wfaevt_" + uuid.uuid4().hex
            c.execute(
                """INSERT INTO workflow_agent_execution_events
                   (id,execution_id,tenant_id,event_type,actor_member_id,payload_json,created_at)
                   VALUES(?,?,?,?,?,?,?)""",
                (
                    event_id, execution_id, project["tenant_id"],
                    "workflow.agent_execution.cancelled", current["id"],
                    json.dumps({
                        "reason": reason,
                        "previous_worker_id": execution["worker_id"],
                        "lease_revoked": True,
                    }, ensure_ascii=False, sort_keys=True, separators=(",", ":")),
                    stamp,
                ),
            )
            return {
                "execution_id": execution_id,
                "status": "CANCELLED",
                "lease_revoked": True,
                "event_id": event_id,
                "cancelled_at": stamp,
            }

    @app.post("/api/v1/projects/{project_id}/workflow-agent-executions/{execution_id}/retry")
    def retry_workflow_agent_execution(
        project_id: str,
        execution_id: str,
        payload: dict = Body(default={}),
        authorization: str = Header(None),
    ):
        """Create a new Agent execution after rejected deliverables; never mutate old artifacts."""
        current = _member_actor(authorization)
        reason = str(payload.get("reason") or "").strip()
        if not reason:
            raise HTTPException(422, "A human retry reason is required")
        if len(reason) > 2000:
            raise HTTPException(422, "reason must be at most 2000 characters")
        stamp = _stamp()
        with conn() as c:
            project = _project_context(c, project_id, current)
            is_platform_admin = (
                current.get("role") == "admin"
                and current.get("tenant_id") == "tenant-default"
            )
            if not is_platform_admin:
                membership = c.execute(
                    "SELECT role FROM project_members WHERE project_id=? AND member_id=?",
                    (project_id, current["id"]),
                ).fetchone()
                if not membership or membership["role"] not in ("owner", "manager", "reviewer"):
                    raise HTTPException(403, "Reviewer role required")
            from app.workflow.stores.agent_execution import create_retry_execution
            result = create_retry_execution(
                c, tenant_id=project["tenant_id"], project_id=project_id,
                execution_id=execution_id, actor_member_id=current["id"],
                reason=reason or "根据交付物审核意见返工", timestamp=stamp,
            )
            if result is None:
                raise HTTPException(409, "Execution is not an active failed attempt or has no rejected artifacts")
            return {
                "execution": _public_execution(result, []),
                "retry_of_execution_id": execution_id,
                "status": "PLANNED",
            }

    @app.post("/api/v1/projects/{project_id}/workflow-agent-executions/{execution_id}/artifacts/{artifact_id}/review")
    def review_workflow_agent_execution_artifact(
        project_id: str,
        execution_id: str,
        artifact_id: str,
        payload: dict = Body(default={}),
        authorization: str = Header(None),
    ):
        """Record a one-time human decision for an Agent-submitted artifact."""
        current = _member_actor(authorization)
        decision = str(payload.get("decision") or "").strip().upper()
        comment = str(payload.get("comment") or "").strip()
        if decision not in ("APPROVE", "REJECT"):
            raise HTTPException(422, "decision must be APPROVE or REJECT")
        if len(comment) > 4000:
            raise HTTPException(422, "comment must be at most 4000 characters")
        if decision == "REJECT" and not comment:
            raise HTTPException(422, "A rejection reason is required")

        stamp = _stamp()
        with conn() as c:
            project = _project_context(c, project_id, current)
            artifact = c.execute(
                """SELECT id,tenant_id,project_id,task_id,artifact_key,title,review_status
                   FROM workflow_agent_execution_artifacts
                   WHERE tenant_id=? AND project_id=? AND execution_id=? AND id=?""",
                (project["tenant_id"], project_id, execution_id, artifact_id),
            ).fetchone()
            if not artifact:
                raise HTTPException(404, "Agent execution artifact not found")
            execution = c.execute(
                """SELECT e.workflow_run_id,e.superseded_by_execution_id,
                          r.status AS workflow_run_status
                   FROM workflow_agent_executions e
                   LEFT JOIN workflow_runs r
                     ON r.tenant_id=e.tenant_id AND r.project_id=e.project_id
                    AND r.id=e.workflow_run_id
                   WHERE e.tenant_id=? AND e.project_id=? AND e.id=? AND e.task_id=?""",
                (project["tenant_id"], project_id, execution_id, artifact["task_id"]),
            ).fetchone()
            if not execution:
                raise HTTPException(404, "Workflow Agent execution not found")
            if execution["superseded_by_execution_id"]:
                raise HTTPException(409, "Superseded Agent execution artifacts are immutable")
            if execution["workflow_run_status"] != "ACTIVE":
                raise HTTPException(409, "Artifacts from a closed Workflow Run cannot be reviewed")

            is_platform_admin = (
                current.get("role") == "admin"
                and current.get("tenant_id") == "tenant-default"
            )
            if not is_platform_admin:
                membership = c.execute(
                    "SELECT role FROM project_members WHERE project_id=? AND member_id=?",
                    (project_id, current["id"]),
                ).fetchone()
                if not membership or membership["role"] not in ("owner", "manager", "reviewer"):
                    raise HTTPException(403, "Reviewer role required")

            if artifact["review_status"] != "PENDING":
                raise HTTPException(409, "Agent execution artifact has already been reviewed")
            status = "APPROVED" if decision == "APPROVE" else "REJECTED"
            revision = c.execute("""SELECT id FROM workflow_artifact_revisions
                WHERE tenant_id=? AND artifact_id=? AND execution_id=?
                ORDER BY revision_number DESC LIMIT 1""",(project["tenant_id"],artifact_id,execution_id)).fetchone()
            if revision:
                from app.workflow.runtime.service import record_agent_artifact_review
                try:
                    record_agent_artifact_review(
                        c, tenant_id=project["tenant_id"], artifact_revision_id=revision["id"],
                        artifact_id=artifact_id, reviewer_member_id=current["id"], decision=status,
                        comment=comment, idempotency_key="legacy-review:"+revision["id"], timestamp=stamp)
                except (ValueError, LookupError) as exc:
                    raise HTTPException(409, str(exc)) from exc
            else:
                updated = c.execute(
                    """UPDATE workflow_agent_execution_artifacts
                       SET review_status=?,review_comment=?,reviewed_by_member_id=?,reviewed_at=?
                       WHERE tenant_id=? AND project_id=? AND execution_id=? AND id=?
                         AND review_status='PENDING'""",
                    (status, comment, current["id"], stamp, project["tenant_id"],
                     project_id, execution_id, artifact_id),
                )
                if updated.rowcount != 1:
                    raise HTTPException(409, "Agent execution artifact review was already recorded")

            event_id = "wfaevt_" + uuid.uuid4().hex
            c.execute(
                """INSERT INTO workflow_agent_execution_events
                   (id,execution_id,tenant_id,event_type,actor_member_id,payload_json,created_at)
                   VALUES(?,?,?,?,?,?,?)""",
                (
                    event_id, execution_id, project["tenant_id"],
                    "workflow.agent_execution.artifact_reviewed", current["id"],
                    json.dumps({
                        "artifact_id": artifact_id,
                        "artifact_key": artifact["artifact_key"],
                        "title": artifact["title"],
                        "decision": decision,
                        "review_status": status,
                        "comment": comment,
                    }, sort_keys=True, separators=(",", ":")),
                    stamp,
                ),
            )
            orchestration = _completion_orchestration_decision(
                c, tenant_id=project["tenant_id"], project_id=project_id,
                task_id=artifact["task_id"], workflow_run_id=execution["workflow_run_id"],
            )
            return {
                "artifact_id": artifact_id,
                "execution_id": execution_id,
                "review_status": status,
                "reviewed_by_member_id": current["id"],
                "reviewed_at": stamp,
                "event_id": event_id,
                "orchestration": orchestration,
                "stage_advanced": False,
            }

    @app.get("/api/v1/projects/{project_id}/workflow-agent-executions/{execution_id}/events")
    def get_workflow_agent_execution_events(
        project_id: str,
        execution_id: str,
        limit: int = 100,
        offset: int = 0,
        authorization: str = Header(None),
    ):
        current = _member_actor(authorization)
        if limit < 1 or limit > 200:
            raise HTTPException(422, "limit must be between 1 and 200")
        if offset < 0:
            raise HTTPException(422, "offset must be non-negative")
        with conn() as c:
            project = _project_context(c, project_id, current)
            execution = c.execute(
                """SELECT id FROM workflow_agent_executions
                   WHERE tenant_id=? AND project_id=? AND id=?""",
                (project["tenant_id"], project_id, execution_id),
            ).fetchone()
            if not execution:
                raise HTTPException(404, "Workflow Agent execution not found")
            member_rows = c.execute(
                """SELECT event_type,actor_member_id,payload_json,created_at,id
                   FROM workflow_agent_execution_events
                   WHERE tenant_id=? AND execution_id=?""",
                (project["tenant_id"], execution_id),
            ).fetchall()
            worker_rows = c.execute(
                """SELECT event_type,worker_id,payload_json,created_at,id
                   FROM workflow_agent_execution_worker_events
                   WHERE tenant_id=? AND execution_id=?""",
                (project["tenant_id"], execution_id),
            ).fetchall()
            combined = [
                {**dict(row), "actor_type": "MEMBER"} for row in member_rows
            ] + [
                {**dict(row), "actor_member_id": None, "actor_type": "WORKER"} for row in worker_rows
            ]
            combined.sort(key=lambda row: (row["created_at"], row["id"]))
            total = len(combined)
            rows = combined[offset:offset + limit]
            return {
                "execution_id": execution_id,
                "items": [_public_event(dict(row)) for row in rows],
                "total": total,
                "limit": limit,
                "offset": offset,
                "has_more": offset + len(rows) < total,
            }
