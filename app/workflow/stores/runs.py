"""Durable task Workflow Run lifecycle and stage-transition history."""
from __future__ import annotations
import json
import uuid
import hashlib
from fastapi import HTTPException

from app.workflow.runtime.service import create_step_instance, transition_step_instance


def workflow_snapshot_digest(snapshot_json):
    parsed = json.loads(snapshot_json)
    canonical = json.dumps(parsed, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _next_event_sequence(c, tenant_id, run_id):
    row = c.execute("SELECT COALESCE(MAX(sequence_no),0) AS n FROM workflow_run_events WHERE tenant_id=? AND workflow_run_id=?",
                    (tenant_id, run_id)).fetchone()
    return int(row["n"] or 0) + 1


def start_workflow_run(c, *, tenant_id, project_id, task_id, actor_member_id,
                       actor_type, stages, stamp, workflow_version_id=None):
    """Create the initial run at task creation; safe to call more than once."""
    existing = c.execute(
        "SELECT id FROM workflow_runs WHERE tenant_id=? AND project_id=? AND task_id=? AND status='ACTIVE' ORDER BY started_at DESC LIMIT 1",
        (tenant_id, project_id, task_id),
    ).fetchone()
    if existing:
        return existing["id"]
    ordered = sorted((x for x in stages if isinstance(x, dict)),
                     key=lambda x: (int(x.get("order", 999)), str(x.get("key", ""))))
    initial = ordered[0] if ordered else {"key": "READY", "name": "待开始"}
    stage_key = str(initial.get("key") or "READY")
    run_id = "wfr_" + uuid.uuid4().hex[:16]
    snapshot_json = json.dumps(stages, ensure_ascii=False)
    c.execute("""INSERT INTO workflow_runs
        (id,tenant_id,project_id,task_id,status,current_stage_key,workflow_snapshot_json,
         workflow_snapshot_sha256,started_at,updated_at,workflow_version_id)
        VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
        (run_id,tenant_id,project_id,task_id,"ACTIVE",stage_key,
         snapshot_json,workflow_snapshot_digest(snapshot_json),stamp,stamp,workflow_version_id))
    c.execute("""INSERT INTO workflow_run_events
        (id,tenant_id,workflow_run_id,project_id,task_id,event_type,from_stage_key,to_stage_key,
         actor_member_id,actor_type,comment,stage_snapshot_json,created_at,sequence_no)
        VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        ("wfre_"+uuid.uuid4().hex[:16],tenant_id,run_id,project_id,task_id,
         "RUN_STARTED",None,stage_key,actor_member_id,actor_type,"",
         json.dumps(initial,ensure_ascii=False),stamp,1))
    create_step_instance(c, tenant_id=tenant_id, workflow_run_id=run_id, step_key=stage_key,
                         step_definition=initial, timestamp=stamp, status="READY", attempt_no=1)
    return run_id


def record_workflow_transition(c, *, tenant_id, project_id, task_id, from_stage,
                               to_stage, actor_member_id, actor_type, comment,
                               stages, stamp):
    """Append an immutable transition event and maintain the run's current projection."""
    latest = c.execute("""SELECT workflow_version_id FROM workflow_runs
        WHERE tenant_id=? AND project_id=? AND task_id=? ORDER BY started_at DESC,id DESC LIMIT 1""",
        (tenant_id,project_id,task_id)).fetchone()
    if latest and latest["workflow_version_id"]:
        raise HTTPException(409, "Use the published Workflow for this task; legacy transitions cannot alter its Run")
    rows = c.execute(
        "SELECT * FROM workflow_runs WHERE tenant_id=? AND project_id=? AND task_id=? AND status='ACTIVE' ORDER BY started_at DESC LIMIT 1",
        (tenant_id, project_id, task_id),
    ).fetchall()
    run = rows[0] if rows else None
    stage_by_key = {str(s.get("key")): s for s in stages if isinstance(s, dict)}
    if run is None:
        # Existing tasks predating run tracking are baselined at the first observed transition.
        run_id = "wfr_" + uuid.uuid4().hex[:16]
        initial = stage_by_key.get(from_stage, {"key": from_stage, "name": from_stage})
        snapshot_json = json.dumps(stages, ensure_ascii=False)
        c.execute("""INSERT INTO workflow_runs
            (id,tenant_id,project_id,task_id,status,current_stage_key,workflow_snapshot_json,
             workflow_snapshot_sha256,started_at,updated_at)
            VALUES(?,?,?,?,?,?,?,?,?,?)""",
            (run_id, tenant_id, project_id, task_id, "ACTIVE", from_stage,
             snapshot_json, workflow_snapshot_digest(snapshot_json), stamp, stamp))
        c.execute("""INSERT INTO workflow_run_events
            (id,tenant_id,workflow_run_id,project_id,task_id,event_type,from_stage_key,to_stage_key,
             actor_member_id,actor_type,comment,stage_snapshot_json,created_at,sequence_no)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            ("wfre_" + uuid.uuid4().hex[:16], tenant_id, run_id, project_id, task_id,
             "RUN_BASELINED", None, from_stage, actor_member_id, actor_type, "",
             json.dumps(initial, ensure_ascii=False), stamp, 1))
    else:
        run_id = run["id"]
        # READY is a task compatibility status; the run tracks the configured initial stage key.
        from_stage = run["current_stage_key"]
    active_step = c.execute(
        "SELECT * FROM workflow_step_instances WHERE tenant_id=? AND workflow_run_id=? "
        "AND status IN ('PENDING','READY','RUNNING') ORDER BY updated_at DESC LIMIT 1",
        (tenant_id, run_id),
    ).fetchone()
    # A runtime transition only closes the current Step when the configured
    # target actually differs. Same-stage events must not manufacture duplicate
    # Step Instances.
    same_stage = str(from_stage or "").upper() == str(to_stage or "").upper()
    if active_step and str(active_step["step_key"]).upper() == str(from_stage).upper() and not same_stage:
        transition_step_instance(c, tenant_id=tenant_id, step_instance_id=active_step["id"],
                                 to_status="COMPLETED", timestamp=stamp)
    target = stage_by_key.get(to_stage, {"key": to_stage, "name": to_stage})
    if not same_stage:
        create_step_instance(c, tenant_id=tenant_id, workflow_run_id=run_id, step_key=to_stage,
                             step_definition=target, timestamp=stamp, status="READY", attempt_no=1)
    c.execute("""INSERT INTO workflow_run_events
        (id,tenant_id,workflow_run_id,project_id,task_id,event_type,from_stage_key,to_stage_key,
         actor_member_id,actor_type,comment,stage_snapshot_json,created_at,sequence_no)
        VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        ("wfre_" + uuid.uuid4().hex[:16], tenant_id, run_id, project_id, task_id,
         "STAGE_TRANSITIONED", from_stage, to_stage, actor_member_id, actor_type,
         comment or "", json.dumps(target, ensure_ascii=False), stamp,
         _next_event_sequence(c, tenant_id, run_id)))
    # Run lifecycle is derived from explicit Workflow configuration, never from
    # reserved stage names. A stage can opt into run_status when it truly closes
    # the Run; otherwise the Run remains ACTIVE.
    target_config = target if isinstance(target, dict) else {}
    lifecycle = str(target_config.get("run_status") or ((target_config.get("node_config") or {}).get("run_status") if isinstance(target_config.get("node_config"), dict) else "") or "").upper()
    status = lifecycle if lifecycle in {"ACTIVE", "COMPLETED", "CANCELLED"} else "ACTIVE"
    completed_at = stamp if status in ("COMPLETED", "CANCELLED") else None
    c.execute("""UPDATE workflow_runs SET current_stage_key=?,status=?,updated_at=?,completed_at=?
        WHERE tenant_id=? AND id=?""",
        (to_stage,status,stamp,completed_at,tenant_id,run_id))
    return run_id
