"""Publish validated, content-addressed snapshots within a project."""
import json
import uuid

from fastapi import HTTPException

from app.workflow.schemas.nodes import validate_workflow_node_config
from app.workflow.stores.runs import workflow_snapshot_digest


def normalize_definition(c, project_id, stages):
    ordered = sorted(stages, key=lambda stage: stage.order)
    keys = {stage.key for stage in ordered}
    if len(keys) != len(stages) or [s.order for s in ordered] != list(range(1, len(stages)+1)):
        raise ValueError("Stage keys must be unique and orders contiguous")
    members = {row["member_id"] for row in c.execute(
        "SELECT member_id FROM project_members WHERE project_id=?", (project_id,)
    ).fetchall()}
    result = []
    for stage in ordered:
        if stage.key != stage.key.strip().upper():
            raise ValueError("Stage keys must be uppercase")
        config = validate_workflow_node_config(stage.key, stage.node_config)
        kind = config["node_type"]
        if kind not in {"MANUAL", "AGENT", "SYSTEM"}:
            raise ValueError(f"{stage.key}: unsupported execution type {kind}")
        identity = {}
        if kind == "AGENT":
            agent = c.execute("""SELECT a.name AS agent_name, a.owner_member_id, m.name AS owner_name
                FROM agents a JOIN agent_project_bindings b ON b.agent_id=a.id AND b.tenant_id=a.tenant_id
                JOIN members m ON m.id=a.owner_member_id AND m.tenant_id=a.tenant_id
                WHERE b.project_id=? AND a.id=? AND b.status='ACTIVE' AND a.status='ACTIVE'
                  AND m.password_status='ACTIVE'""",(project_id,stage.agent_id)).fetchone()
            if not agent:
                raise ValueError(f"{stage.key}: choose an active project Agent")
            identity = dict(agent)
            if not stage.reject_target_key or stage.reject_target_key not in keys:
                raise ValueError(f"{stage.key}: choose a review rejection target")
        elif stage.agent_id or stage.reject_target_key:
            raise ValueError(f"{stage.key}: Agent identity and review paths require an Agent node")
        actors = config["actor_member_ids"]
        if kind == "MANUAL" and not actors:
            raise ValueError(f"{stage.key}: configure a human actor")
        if (actors and kind != "MANUAL") or not set(actors) <= members:
            raise ValueError(f"{stage.key}: invalid human actors")
        targets = set(stage.next_keys)
        gate = config.get("gate")
        if gate and gate["enabled"]:
            if not set(gate["approver_member_ids"]) <= members or not gate["approved_next_key"]:
                raise ValueError(f"{stage.key}: configure gate approvers and approval target")
            targets.update([gate["approved_next_key"],gate["rejected_next_key"]])
        if not targets <= keys:
            raise ValueError(f"{stage.key}: unknown transition target")
        if stage.run_status not in (None,"ACTIVE"):
            raise ValueError("Published runs finish after executing a terminal step")
        result.append({**stage.model_dump(exclude_none=True), **identity, "node_config":config,
                       "next_keys":list(dict.fromkeys(stage.next_keys))})
    return result


def publish_version(c, project_id, member_id, stages, stamp, event):
    project = c.execute("SELECT tenant_id,status FROM projects WHERE id=? FOR UPDATE",(project_id,)).fetchone()
    if not project or project["status"] != "ACTIVE":
        raise HTTPException(409, "An active project is required")
    tenant = project["tenant_id"]
    try:
        snapshot = json.dumps(normalize_definition(c, project_id, stages),ensure_ascii=False)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    digest = workflow_snapshot_digest(snapshot)
    previous = c.execute("SELECT * FROM workflow_versions WHERE tenant_id=? AND project_id=? AND snapshot_sha256=?",
                         (tenant,project_id,digest)).fetchone()
    if previous:
        return dict(previous)
    version = c.execute("""INSERT INTO workflow_versions
        (id,tenant_id,project_id,version_number,snapshot_json,snapshot_sha256,published_by,published_at)
        SELECT ?,?,?,COALESCE(MAX(version_number),0)+1,?,?,?,? FROM workflow_versions
        WHERE tenant_id=? AND project_id=? RETURNING *""",
        ("wfv_"+uuid.uuid4().hex,tenant,project_id,snapshot,digest,member_id,stamp,tenant,project_id)).fetchone()
    event(c,"workflow.version.published",member_id,None,
          {"project_id":project_id,"version_id":version["id"],"sha256":digest},tenant_override=tenant)
    return dict(version)


def version_stages(c, tenant_id, project_id, version_id):
    version = c.execute("SELECT * FROM workflow_versions WHERE tenant_id=? AND project_id=? AND id=?",
                        (tenant_id,project_id,version_id)).fetchone()
    if not version:
        raise HTTPException(404, "Workflow version not found")
    if workflow_snapshot_digest(version["snapshot_json"]) != version["snapshot_sha256"]:
        raise HTTPException(409, "Workflow version integrity check failed")
    return json.loads(version["snapshot_json"])
