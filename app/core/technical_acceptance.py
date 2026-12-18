"""Task-scoped technical evidence. It never records Requirement/QA acceptance."""

from hashlib import sha256
import json
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

SCOPE_EVENT = "task.technical_acceptance.scoped"
DIGEST = r"^[0-9a-f]{64}$"
CRITERION_ID = r"^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,63}$"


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
    criterion_id: str = Field(pattern=CRITERION_ID)
    outcome: Literal["PASS", "FAIL", "NOT_RUN"]
    note: str = Field(min_length=1, max_length=1000)
    evidence: list[TechnicalEvidence] = Field(default_factory=list, max_length=4)


class TechnicalSubmission(StrictInput):
    scope_sha256: str = Field(pattern=DIGEST)
    run_id: str = Field(min_length=1, max_length=120)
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


def current_technical_baseline(c, origin):
    """Read the sole authoritative current source; don't copy the QA snapshot.

    Standalone develop works without the pilot migration. In a combined build,
    an opted-in requirement must use the versioned baseline, not stale text.
    """
    current = None
    if c.execute("SELECT to_regclass('public.acceptance_baselines') AS name").fetchone()["name"]:
        current = c.execute("""SELECT id,generation,manifest FROM acceptance_baselines
            WHERE tenant_id=? AND project_id=? AND requirement_id=? ORDER BY generation DESC LIMIT 1""",
            (origin["tenant_id"], origin["project_id"], origin["requirement_id"])).fetchone()
    if current:
        manifest = current["manifest"]
        if not isinstance(manifest, dict) or not isinstance(manifest.get("criteria"), list) or not manifest["criteria"]:
            raise HTTPException(409, "The current versioned acceptance baseline is invalid")
        source = {"kind": "VERSIONED", "id": current["id"], "generation": current["generation"],
                  **{key: manifest[key] for key in ("repository", "commit_sha", "path", "blob_sha256")}}
        criteria = manifest["criteria"]
    else:
        source = {"kind": "REQUIREMENT_TEXT", "description_sha256": content_digest(origin["requirement_description"])}
        criteria = criteria_from_requirement(origin["acceptance_criteria"])
    return source, criteria, content_digest(
        {"requirement_id": origin["requirement_id"], "source": source, "criteria": criteria}
    )


def lock_technical_requirement(c, task_id):
    """Hold the requirement's current basis through a technical decision."""
    c.execute("""SELECT r.id FROM requirements r JOIN tasks t ON t.requirement_id=r.id
        WHERE t.id=? FOR SHARE OF r""", (task_id,)).fetchone()


def new_task_requires_scope(c, origin, task_id):
    return c.execute("""SELECT 1 FROM events WHERE tenant_id=?
        AND payload::jsonb->>'technical_acceptance_scope_version'='1'
        AND ((event_type='task.created' AND task_id=?)
          OR (event_type='task.work_package.created' AND task_id=(
                SELECT parent_task_id FROM task_work_packages WHERE child_task_id=? AND tenant_id=?
              ) AND payload::jsonb->>'child_task_id'=?)) LIMIT 1""",
        (origin["tenant_id"], task_id, task_id, origin["tenant_id"], task_id)).fetchone() is not None


def task_technical_scope(c, task_id):
    origin = c.execute("""SELECT r.id AS requirement_id,r.status AS requirement_status,
        r.title AS requirement_title,r.description AS requirement_description,r.acceptance_criteria,p.tenant_id,p.id AS project_id,t.status AS task_status,
        EXISTS(SELECT 1 FROM task_work_packages w WHERE w.child_task_id=t.id AND w.tenant_id=p.tenant_id
               AND w.project_id=p.id) AS work_package
        FROM tasks t JOIN requirements r ON r.id=t.requirement_id
        JOIN projects p ON p.id=r.project_id WHERE t.id=?""", (task_id,)).fetchone()
    if not origin:
        return None
    baseline_source, criteria, baseline = current_technical_baseline(c, origin)
    selected = c.execute("""SELECT payload FROM events WHERE tenant_id=? AND task_id=? AND event_type=?
        ORDER BY (payload::jsonb->>'generation')::integer DESC LIMIT 1""",
        (origin["tenant_id"], task_id, SCOPE_EVENT)).fetchone()
    scope = json.loads(selected["payload"]) if selected else None
    required = scope or baseline_source["kind"] == "VERSIONED" or new_task_requires_scope(c, origin, task_id)
    run = c.execute("""SELECT id,workflow_version_id,workflow_snapshot_sha256 FROM workflow_runs
        WHERE tenant_id=? AND project_id=? AND task_id=? ORDER BY started_at DESC,id DESC LIMIT 1""",
        (origin["tenant_id"], origin["project_id"], task_id)).fetchone()
    if scope and scope["baseline_sha256"] != baseline:
        state = "STALE"
    elif not criteria:
        state = "NO_CRITERIA"
    elif not scope:
        state = "UNSCOPED_REQUIRED" if required else "LEGACY_UNSCOPED"
    else:
        state = "SCOPED" if scope["criterion_ids"] else "NOT_APPLICABLE"
    selected_ids = set(scope["criterion_ids"]) if scope and state == "SCOPED" else set()
    has_technical_attempt = scope and c.execute("""SELECT 1 FROM events WHERE tenant_id=? AND task_id=?
        AND event_type='artifact.submitted' AND payload::jsonb->'technical_acceptance' IS NOT NULL LIMIT 1""",
        (origin["tenant_id"], task_id)).fetchone()
    return {
        "state": state, "task_id": task_id, "work_package": origin["work_package"],
        "can_mark_not_applicable": not bool(has_technical_attempt), "requirement_id": origin["requirement_id"],
        "requirement_title": origin["requirement_title"], "requirement_description": origin["requirement_description"],
        "baseline_sha256": baseline, "baseline_source": baseline_source,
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
    if not selected and not scope["can_mark_not_applicable"]:
        raise HTTPException(409, "A task with technical evidence cannot be marked not applicable")
    if selected and scope["work_package"]:
        raise HTTPException(409, "A Work Package is supporting work; assign these criteria to an independent Task and Run")
    criteria = [row["id"] for row in scope["criteria"] if row["id"] in selected]
    if len(criteria) != len(selected):
        raise HTTPException(422, "Scope refers to an unknown requirement criterion")
    previous = [row["id"] for row in scope["criteria"] if row["applicable"]]
    if scope["state"] in ("SCOPED", "NOT_APPLICABLE") and criteria == previous and body.reason == scope["reason"]:
        return public_technical_scope(scope)
    payload = {"requirement_id": scope["requirement_id"], "baseline_sha256": scope["baseline_sha256"],
               "baseline_source": scope["baseline_source"], "criterion_ids": criteria,
               "reason": body.reason, "generation": scope["generation"] + 1}
    payload["scope_sha256"] = content_digest({"task_id": task_id, **payload})
    event(c, SCOPE_EVENT, actor_id, task_id, payload, tenant_override=scope["tenant_id"])
    return public_technical_scope(task_technical_scope(c, task_id))


def submission_manifest(c, scope, body, artifact_version_id):
    if body is None:
        return None
    if not scope or scope["state"] != "SCOPED" or body.scope_sha256 != scope["scope_sha256"]:
        raise HTTPException(409, "Technical submission refers to an undefined or changed task scope")
    if not scope["run_id"] or body.run_id != scope["run_id"]:
        raise HTTPException(409, detail={"message": "Technical submission belongs to another Run; reload and gather current evidence",
                                         "code": "TECHNICAL_RUN_CHANGED"})
    applicable = {row["id"] for row in scope["criteria"] if row["applicable"]}
    if any(row.criterion_id not in applicable for row in body.checks):
        raise HTTPException(422, "Technical evidence contains a criterion outside this task's scope")
    body_json = body.model_dump(mode="json")
    if len(json.dumps(body_json, ensure_ascii=False).encode("utf-8")) > 65536:
        raise HTTPException(422, "Technical evidence exceeds the maximum encoded size")
    passed_digests = sorted({e.sha256 for row in body.checks if row.outcome == "PASS" for e in row.evidence})
    if passed_digests:
        prior = c.execute("""SELECT 1 FROM events e
            CROSS JOIN LATERAL jsonb_array_elements(e.payload::jsonb->'technical_acceptance'->'checks') AS prior_check
            CROSS JOIN LATERAL jsonb_array_elements(prior_check->'evidence') AS prior_evidence
            WHERE e.tenant_id=? AND e.task_id=? AND e.event_type='artifact.submitted'
            AND e.payload::jsonb->'technical_acceptance'->>'run_id'<>?
            AND prior_evidence->>'sha256'=ANY(?) LIMIT 1""",
            (scope["tenant_id"], scope["task_id"], body.run_id, passed_digests)).fetchone()
        if prior:
            raise HTTPException(409, detail={"message": "This evidence digest is already tied to an earlier Run",
                                             "code": "TECHNICAL_EVIDENCE_REUSED"})
    return {
        **body_json, "requirement_id": scope["requirement_id"], "artifact_version_id": artifact_version_id,
        "baseline_sha256": scope["baseline_sha256"], "baseline_source": scope["baseline_source"], "run_id": scope["run_id"],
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
    if scope["work_package"]:
        return ["TECHNICAL_WORK_PACKAGE_SCOPE_UNSUPPORTED"]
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
