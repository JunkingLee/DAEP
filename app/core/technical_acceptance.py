"""Task-scoped technical evidence. It never records Requirement/QA acceptance."""

from hashlib import sha256
import json
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

SCOPE_EVENT = "task.technical_acceptance.scoped"
REQUIRED_EVENT = "task.technical_acceptance.required"
DIGEST = r"^[0-9a-f]{64}$"


class StrictInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class ScopeIn(StrictInput):
    baseline_sha256: str = Field(pattern=DIGEST)
    criterion_ids: list[str] = Field(max_length=100)
    reason: str = Field(min_length=1, max_length=1000)

    @field_validator("criterion_ids")
    @classmethod
    def unique_ids(cls, value):
        if len(set(value)) != len(value):
            raise ValueError("Criterion IDs must be unique")
        return value


class TechnicalEvidence(StrictInput):
    reference: str = Field(min_length=1, max_length=1000)
    sha256: str = Field(pattern=DIGEST)


class TechnicalCheck(StrictInput):
    criterion_id: str = Field(pattern=r"^AC-[0-9]+$", max_length=12)
    outcome: Literal["PASS", "FAIL", "NOT_RUN"]
    note: str = Field(min_length=1, max_length=1000)
    evidence: list[TechnicalEvidence] = Field(default_factory=list, max_length=4)


class TechnicalSubmission(StrictInput):
    scope_sha256: str = Field(pattern=DIGEST)
    checks: list[TechnicalCheck] = Field(max_length=100)

    @field_validator("checks")
    @classmethod
    def unique_checks(cls, value):
        if len({row.criterion_id for row in value}) != len(value):
            raise ValueError("Each criterion can appear only once")
        return value


class TechnicalConfirmation(StrictInput):
    scope_sha256: str = Field(pattern=DIGEST)
    confirmed_criterion_ids: list[str] = Field(min_length=1, max_length=100)


def content_digest(value):
    text = json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    return sha256(text.encode("utf-8")).hexdigest()


def criteria_from_requirement(raw):
    rows = json.loads(raw or "[]")
    return [{"id": f"AC-{i + 1:02d}", "text": item}
            for i, item in enumerate(rows) if isinstance(item, str) and item.strip()]


def mark_technical_scope_required(c, event, actor_id, task_id, requirement):
    if criteria_from_requirement(requirement["acceptance_criteria"]):
        event(c, REQUIRED_EVENT, actor_id, task_id, {"requirement_id": requirement["id"]})


def task_technical_scope(c, task_id):
    origin = c.execute("""SELECT r.id AS requirement_id,r.status AS requirement_status,
        r.acceptance_criteria,p.tenant_id,p.id AS project_id,t.status AS task_status
        FROM tasks t JOIN requirements r ON r.id=t.requirement_id
        JOIN projects p ON p.id=r.project_id WHERE t.id=?""", (task_id,)).fetchone()
    if not origin:
        return None
    criteria = criteria_from_requirement(origin["acceptance_criteria"])
    baseline = content_digest({"requirement_id": origin["requirement_id"], "criteria": criteria})
    selected = c.execute("""SELECT payload FROM events WHERE tenant_id=? AND task_id=? AND event_type=?
        ORDER BY (payload::jsonb->>'generation')::integer DESC LIMIT 1""",
        (origin["tenant_id"], task_id, SCOPE_EVENT)).fetchone()
    scope = json.loads(selected["payload"]) if selected else None
    required = scope or c.execute("""SELECT 1 FROM events WHERE tenant_id=? AND task_id=? AND event_type=?
        LIMIT 1""", (origin["tenant_id"], task_id, REQUIRED_EVENT)).fetchone()
    run = c.execute("""SELECT wr.id,wr.workflow_version_id,wr.workflow_snapshot_sha256 FROM workflow_runs wr
        WHERE wr.tenant_id=? AND wr.project_id=? AND (wr.task_id=? OR wr.task_id=(
            SELECT parent_task_id FROM task_work_packages WHERE child_task_id=? AND tenant_id=? AND project_id=?
        )) ORDER BY (wr.task_id=?) DESC,wr.started_at DESC,wr.id DESC LIMIT 1""",
        (origin["tenant_id"], origin["project_id"], task_id, task_id, origin["tenant_id"], origin["project_id"], task_id)).fetchone()
    if scope and scope["baseline_sha256"] != baseline:
        state = "STALE"
    elif not criteria:
        state = "NO_CRITERIA"
    elif not scope:
        state = "UNSCOPED_REQUIRED" if required else "LEGACY_UNSCOPED"
    else:
        state = "SCOPED" if scope["criterion_ids"] else "NOT_APPLICABLE"
    selected_ids = set(scope["criterion_ids"]) if scope and state == "SCOPED" else set()
    return {
        "state": state, "task_id": task_id, "requirement_id": origin["requirement_id"], "baseline_sha256": baseline,
        "scope_sha256": scope["scope_sha256"] if scope and state in ("SCOPED", "NOT_APPLICABLE") else None,
        "generation": scope["generation"] if scope else 0, "reason": scope["reason"] if scope else "",
        "criteria": [{**row, "applicable": row["id"] in selected_ids} for row in criteria],
        "run_id": run["id"] if run else None, "workflow_version_id": run["workflow_version_id"] if run else None,
        "workflow_sha256": run["workflow_snapshot_sha256"] if run else None,
        "project_id": origin["project_id"], "tenant_id": origin["tenant_id"],
        "task_status": origin["task_status"], "requirement_status": origin["requirement_status"],
    }


def public_technical_scope(scope):
    if not scope:
        return None
    return {k: v for k, v in scope.items() if k not in {"tenant_id", "task_status", "requirement_status"}}


def configure_technical_scope(c, task_id, scope, body, actor_id, event):
    if scope["requirement_status"] == "ACCEPTED" or scope["task_status"] in ("DONE", "CANCELLED", "CLOSED", "ARCHIVED"):
        raise HTTPException(409, "Technical evidence scope can only be configured on an open task and requirement")
    if body.baseline_sha256 != scope["baseline_sha256"]:
        raise HTTPException(409, "Requirement criteria changed; reload before configuring the scope")
    if not scope["criteria"]:
        raise HTTPException(409, "Requirement has no acceptance criteria")
    selected = set(body.criterion_ids)
    criteria = [row["id"] for row in scope["criteria"] if row["id"] in selected]
    if len(criteria) != len(selected):
        raise HTTPException(422, "Scope refers to an unknown requirement criterion")
    previous = [row["id"] for row in scope["criteria"] if row["applicable"]]
    if scope["state"] in ("SCOPED", "NOT_APPLICABLE") and criteria == previous and body.reason == scope["reason"]:
        return public_technical_scope(scope)
    payload = {"requirement_id": scope["requirement_id"], "baseline_sha256": scope["baseline_sha256"],
               "criterion_ids": criteria, "reason": body.reason, "generation": scope["generation"] + 1}
    payload["scope_sha256"] = content_digest({"task_id": task_id, **payload})
    event(c, SCOPE_EVENT, actor_id, task_id, payload, tenant_override=scope["tenant_id"])
    return public_technical_scope(task_technical_scope(c, task_id))


def submission_manifest(scope, body, artifact_version_id):
    if body is None:
        return None
    if not scope or scope["state"] != "SCOPED" or body.scope_sha256 != scope["scope_sha256"]:
        raise HTTPException(409, "Technical submission refers to an undefined or changed task scope")
    applicable = {row["id"] for row in scope["criteria"] if row["applicable"]}
    if any(row.criterion_id not in applicable for row in body.checks):
        raise HTTPException(422, "Technical evidence contains a criterion outside this task's scope")
    body_json = body.model_dump(mode="json")
    if len(json.dumps(body_json, ensure_ascii=False).encode("utf-8")) > 65536:
        raise HTTPException(422, "Technical evidence exceeds the maximum encoded size")
    return {
        **body_json, "requirement_id": scope["requirement_id"], "artifact_version_id": artifact_version_id,
        "baseline_sha256": scope["baseline_sha256"], "run_id": scope["run_id"],
        "workflow_version_id": scope["workflow_version_id"], "workflow_sha256": scope["workflow_sha256"],
    }


def review_blockers(scope, manifest, version_id):
    if not scope:
        return []
    if scope["state"] == "UNSCOPED_REQUIRED":
        return ["TASK_SCOPE_REQUIRED"]
    if scope["state"] == "STALE":
        return ["BASELINE_CHANGED"]
    if scope["state"] != "SCOPED":
        return []
    if not scope["run_id"]:
        return ["TECHNICAL_RUN_MISSING"]
    if not manifest:
        return ["TECHNICAL_EVIDENCE_MISSING"]
    if (manifest.get("artifact_version_id") != version_id
            or any(manifest.get(key) != scope[key] for key in
                   ("requirement_id", "scope_sha256", "baseline_sha256", "run_id", "workflow_version_id", "workflow_sha256"))):
        return ["TECHNICAL_EVIDENCE_STALE"]
    by_id = {check["criterion_id"]: check for check in manifest["checks"]}
    issues = set()
    for row in scope["criteria"]:
        if not row["applicable"]:
            continue
        item = by_id.get(row["id"])
        if item is None or item["outcome"] == "NOT_RUN":
            issues.add("TECHNICAL_EVIDENCE_MISSING")
        elif item["outcome"] == "FAIL":
            issues.add("TECHNICAL_CHECK_FAILED")
        elif not item["evidence"]:
            issues.add("TECHNICAL_EVIDENCE_MISSING")
    return sorted(issues)


def artifact_technical_manifest(c, scope, version_id):
    if not scope or not version_id:
        return None
    source = c.execute("""SELECT payload FROM events WHERE tenant_id=? AND task_id=?
        AND event_type='artifact.submitted' AND payload::jsonb->>'artifact_version_id'=?
        ORDER BY created_at DESC,id DESC LIMIT 1""", (scope["tenant_id"], scope["task_id"], version_id)).fetchone()
    return json.loads(source["payload"]).get("technical_acceptance") if source else None


def validate_technical_decision(scope, manifest, version_id, decision, comment, confirmation):
    blockers = review_blockers(scope, manifest, version_id)
    details = {"scope_state": scope["state"], "requirement_id": scope["requirement_id"],
               "scope_sha256": scope["scope_sha256"], "baseline_sha256": scope["baseline_sha256"],
               "run_id": scope["run_id"], "artifact_version_id": version_id, "submission": manifest,
               "applicable_criterion_ids": [row["id"] for row in scope["criteria"] if row["applicable"]],
               "blockers": blockers}
    if decision != "APPROVE" or scope["state"] not in ("SCOPED", "UNSCOPED_REQUIRED", "STALE"):
        return details
    if blockers:
        raise HTTPException(409, detail={"message": "Technical acceptance evidence blocks artifact approval",
                                         "blockers": blockers})
    try:
        checked = TechnicalConfirmation.model_validate(confirmation)
    except ValidationError:
        raise HTTPException(422, "A structured technical review confirmation is required") from None
    if not comment or checked.scope_sha256 != scope["scope_sha256"]:
        raise HTTPException(409, "Confirm the current technical scope and record your technical conclusion")
    verified = checked.confirmed_criterion_ids
    if len(verified) != len(set(verified)) or set(verified) != set(details["applicable_criterion_ids"]):
        raise HTTPException(422, "Technical confirmation must cover exactly this task's applicable criteria")
    details["confirmed_criterion_ids"] = sorted(verified)
    details["technical_conclusion"] = comment
    return details


def require_confirmed_technical_delivery(c, task_id, version_id=None):
    scope = task_technical_scope(c, task_id)
    if not scope or scope["state"] in ("NO_CRITERIA", "LEGACY_UNSCOPED"):
        return
    if scope["state"] == "NOT_APPLICABLE":
        return
    if scope["state"] in ("UNSCOPED_REQUIRED", "STALE"):
        raise HTTPException(409, "Assign the task's applicable acceptance criteria before delivery")
    if not version_id:
        version = c.execute("""SELECT id FROM artifact_versions WHERE task_id=?
            ORDER BY version_number DESC LIMIT 1""", (task_id,)).fetchone()
        version_id = version["id"] if version else None
    audit = c.execute("""SELECT payload FROM events WHERE tenant_id=? AND task_id=?
        AND event_type='artifact.version.reviewed' AND payload::jsonb->>'artifact_version_id'=?
        ORDER BY created_at DESC,id DESC LIMIT 1""", (scope["tenant_id"], task_id, version_id)).fetchone() if version_id else None
    payload = json.loads(audit["payload"]) if audit else {}
    confirmation = payload.get("technical_acceptance") or {}
    if (payload.get("decision") != "APPROVE" or not confirmation.get("confirmed_criterion_ids")
            or review_blockers(scope, confirmation.get("submission"), version_id)):
        raise HTTPException(409, "Approve the latest artifact under the current technical scope before delivery")
