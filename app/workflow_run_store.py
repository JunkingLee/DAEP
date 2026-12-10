"""Durable task Workflow Run lifecycle and stage-transition history."""
from __future__ import annotations
import json
import uuid
import hashlib


def workflow_snapshot_digest(snapshot_json):
    parsed = json.loads(snapshot_json)
    canonical = json.dumps(parsed, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def ensure_workflow_run_schema(conn_factory):
    with conn_factory() as c:
        # PostgreSQL schema and event-sequence backfill are owned by Alembic.
        # This helper remains only for the temporary legacy SQLite test suite.
        if hasattr(c, "c"):
            return
        c.execute("""CREATE TABLE IF NOT EXISTS workflow_runs (
            id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL, project_id TEXT NOT NULL,
            task_id TEXT NOT NULL, status TEXT NOT NULL CHECK(status IN ('ACTIVE','COMPLETED','CANCELLED')),
            current_stage_key TEXT NOT NULL, workflow_snapshot_json TEXT NOT NULL,
            started_at TEXT NOT NULL, updated_at TEXT NOT NULL, completed_at TEXT,
            parent_run_id TEXT, restart_idempotency_key TEXT, restart_reason TEXT,
            UNIQUE(tenant_id, id)
        )""")
        columns = {row["name"] for row in c.execute("PRAGMA table_info(workflow_runs)").fetchall()}
        if "workflow_snapshot_sha256" not in columns:
            c.execute("ALTER TABLE workflow_runs ADD COLUMN workflow_snapshot_sha256 TEXT")
        if "parent_run_id" not in columns:
            c.execute("ALTER TABLE workflow_runs ADD COLUMN parent_run_id TEXT")
        if "restart_idempotency_key" not in columns:
            c.execute("ALTER TABLE workflow_runs ADD COLUMN restart_idempotency_key TEXT")
        if "restart_reason" not in columns:
            c.execute("ALTER TABLE workflow_runs ADD COLUMN restart_reason TEXT")
        c.execute("""CREATE UNIQUE INDEX IF NOT EXISTS idx_workflow_runs_restart_idempotency
            ON workflow_runs(tenant_id,project_id,task_id,restart_idempotency_key)
            WHERE restart_idempotency_key IS NOT NULL""")
        c.execute("""CREATE INDEX IF NOT EXISTS idx_workflow_runs_project_stage
            ON workflow_runs(tenant_id,project_id,status,current_stage_key,updated_at DESC)""")
        c.execute("""CREATE INDEX IF NOT EXISTS idx_workflow_runs_task
            ON workflow_runs(tenant_id,project_id,task_id,started_at DESC)""")
        duplicate = c.execute("""SELECT tenant_id,project_id,task_id,COUNT(*) AS active_count
            FROM workflow_runs WHERE status='ACTIVE'
            GROUP BY tenant_id,project_id,task_id HAVING COUNT(*)>1 LIMIT 1""").fetchone()
        if duplicate:
            raise RuntimeError(
                "Multiple ACTIVE Workflow Runs exist for task "
                f"{duplicate['task_id']} (tenant {duplicate['tenant_id']}); "
                "reconcile run history before enabling the one-active-run constraint"
            )
        c.execute("""CREATE UNIQUE INDEX IF NOT EXISTS idx_workflow_runs_one_active_task
            ON workflow_runs(tenant_id,project_id,task_id) WHERE status='ACTIVE'""")
        c.execute("""CREATE TABLE IF NOT EXISTS workflow_run_events (
            id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL, workflow_run_id TEXT NOT NULL,
            project_id TEXT NOT NULL, task_id TEXT NOT NULL, event_type TEXT NOT NULL,
            from_stage_key TEXT, to_stage_key TEXT NOT NULL, actor_member_id TEXT,
            actor_type TEXT NOT NULL DEFAULT 'MEMBER', comment TEXT NOT NULL DEFAULT '',
            stage_snapshot_json TEXT NOT NULL, created_at TEXT NOT NULL, sequence_no INTEGER NOT NULL DEFAULT 0
        )""")
        c.execute("""CREATE INDEX IF NOT EXISTS idx_workflow_run_events_run
            ON workflow_run_events(tenant_id,workflow_run_id,created_at,id)""")
        columns = {row["name"] for row in c.execute("PRAGMA table_info(workflow_run_events)").fetchall()}
        if "sequence_no" not in columns:
            c.execute("ALTER TABLE workflow_run_events ADD COLUMN sequence_no INTEGER NOT NULL DEFAULT 0")
        # PostgreSQL legacy rows are backfilled by migration RC66. SQLite preserves
        # historical physical insertion order with rowid during its in-place upgrade.
        if not hasattr(c, "c"):
            legacy = c.execute("""SELECT id FROM workflow_run_events WHERE sequence_no=0
                ORDER BY tenant_id,workflow_run_id,created_at,
                CASE WHEN event_type IN ('RUN_STARTED','RUN_BASELINED') THEN 0 ELSE 1 END,rowid""").fetchall()
            counters = {}
            for event in legacy:
                row = c.execute("SELECT tenant_id,workflow_run_id FROM workflow_run_events WHERE id=?", (event["id"],)).fetchone()
                key = (row["tenant_id"], row["workflow_run_id"])
                counters[key] = counters.get(key, 0) + 1
                c.execute("UPDATE workflow_run_events SET sequence_no=? WHERE id=?", (counters[key], event["id"]))
        c.execute("""CREATE INDEX IF NOT EXISTS idx_workflow_run_events_sequence
            ON workflow_run_events(tenant_id,workflow_run_id,sequence_no)""")


def _next_event_sequence(c, tenant_id, run_id):
    row = c.execute("SELECT COALESCE(MAX(sequence_no),0) AS n FROM workflow_run_events WHERE tenant_id=? AND workflow_run_id=?",
                    (tenant_id, run_id)).fetchone()
    return int(row["n"] or 0) + 1


def start_workflow_run(c, *, tenant_id, project_id, task_id, actor_member_id,
                       actor_type, stages, stamp):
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
         workflow_snapshot_sha256,started_at,updated_at)
        VALUES(?,?,?,?,?,?,?,?,?,?)""",
        (run_id,tenant_id,project_id,task_id,"ACTIVE",stage_key,
         snapshot_json,workflow_snapshot_digest(snapshot_json),stamp,stamp))
    c.execute("""INSERT INTO workflow_run_events
        (id,tenant_id,workflow_run_id,project_id,task_id,event_type,from_stage_key,to_stage_key,
         actor_member_id,actor_type,comment,stage_snapshot_json,created_at,sequence_no)
        VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        ("wfre_"+uuid.uuid4().hex[:16],tenant_id,run_id,project_id,task_id,
         "RUN_STARTED",None,stage_key,actor_member_id,actor_type,"",
         json.dumps(initial,ensure_ascii=False),stamp,1))
    return run_id


def record_workflow_transition(c, *, tenant_id, project_id, task_id, from_stage,
                               to_stage, actor_member_id, actor_type, comment,
                               stages, stamp):
    """Append an immutable transition event and maintain the run's current projection."""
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
    target = stage_by_key.get(to_stage, {"key": to_stage, "name": to_stage})
    c.execute("""INSERT INTO workflow_run_events
        (id,tenant_id,workflow_run_id,project_id,task_id,event_type,from_stage_key,to_stage_key,
         actor_member_id,actor_type,comment,stage_snapshot_json,created_at,sequence_no)
        VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        ("wfre_" + uuid.uuid4().hex[:16], tenant_id, run_id, project_id, task_id,
         "STAGE_TRANSITIONED", from_stage, to_stage, actor_member_id, actor_type,
         comment or "", json.dumps(target, ensure_ascii=False), stamp,
         _next_event_sequence(c, tenant_id, run_id)))
    if to_stage == "DONE":
        status = "COMPLETED"
    elif to_stage in ("CANCELLED", "CLOSED", "ARCHIVED"):
        status = "CANCELLED"
    else:
        status = "ACTIVE"
    completed_at = stamp if status in ("COMPLETED", "CANCELLED") else None
    c.execute("""UPDATE workflow_runs SET current_stage_key=?,status=?,updated_at=?,completed_at=?
        WHERE tenant_id=? AND id=?""",
        (to_stage,status,stamp,completed_at,tenant_id,run_id))
    return run_id
