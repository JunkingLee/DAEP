"""Versioned acceptance for one published, delivered Task in an opted-in requirement."""
from hashlib import sha256
import json
import re
from typing import Literal
from urllib.parse import urlsplit
from uuid import uuid4

from fastapi import Header, HTTPException
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.core.technical_acceptance import require_confirmed_technical_delivery
from app.workflow.api.delivery import enforce_published_run_complete

SHA256_PATTERN = "^[0-9a-f]{64}$"
CRITERION_PATTERN = "^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,63}$"
EvidenceKind = Literal["SIMULATION", "DEVICE"]


class IntakeModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class AcceptanceCriterionIn(IntakeModel):
    id: str = Field(pattern=CRITERION_PATTERN)
    text: str = Field(min_length=1, max_length=1200)
    evidence_kind: EvidenceKind


class AcceptanceBaselineIn(IntakeModel):
    repository: str = Field(max_length=200, pattern=r"^[a-zA-Z0-9_.-]+/[a-zA-Z0-9_.-]+$")
    commit_sha: str = Field(pattern="^[0-9a-f]{40}$")
    path: str = Field(min_length=1, max_length=512)
    blob_sha256: str = Field(pattern=SHA256_PATTERN)
    criteria: list[AcceptanceCriterionIn] = Field(min_length=1, max_length=25)

    @field_validator("path")
    @classmethod
    def relative_source_path(cls, value):
        if any(part in ("", ".", "..") for part in value.split("/")) or "\\" in value or any(ord(ch) < 32 for ch in value):
            raise ValueError("The spec path must be a repository-relative file")
        return value

    @model_validator(mode="after")
    def unique_criterion_ids(self):
        if len({x.id for x in self.criteria}) != len(self.criteria):
            raise ValueError("Criterion IDs must be unique")
        return self


class AcceptanceEvidenceItemIn(IntakeModel):
    criterion_id: str = Field(pattern=CRITERION_PATTERN)
    kind: EvidenceKind
    result: Literal["PASS", "FAIL"]
    uri: str = Field(min_length=1, max_length=2048)
    sha256: str = Field(pattern=SHA256_PATTERN)
    environment: str = Field(min_length=1, max_length=200)

    @field_validator("uri")
    @classmethod
    def https_reference(cls, value):
        ref = urlsplit(value)
        if ref.scheme != "https" or not ref.hostname or ref.username or ref.password:
            raise ValueError("Use an HTTPS evidence reference without credentials")
        return value


class AcceptanceEvidenceIn(IntakeModel):
    snapshot_sha256: str = Field(pattern=SHA256_PATTERN)
    evidence: list[AcceptanceEvidenceItemIn] = Field(min_length=1, max_length=25)

    @model_validator(mode="after")
    def unique_criterion_ids(self):
        if len({item.criterion_id for item in self.evidence}) != len(self.evidence):
            raise ValueError("Provide at most one authoritative item for each criterion")
        return self


def acceptance_digest(value):
    return sha256(json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()


def current_baseline(c, tenant, project_id, requirement_id):
    row = c.execute("""SELECT id,generation,manifest,confirmed_by,confirmed_at FROM acceptance_baselines
        WHERE tenant_id=? AND project_id=? AND requirement_id=? ORDER BY generation DESC LIMIT 1""",
        (tenant, project_id, requirement_id)).fetchone()
    return {**row["manifest"], "id": row["id"], "generation": row["generation"],
        "confirmed_by": row["confirmed_by"], "confirmed_at": row["confirmed_at"]} if row else None


def lock_acceptance_requirement(c, rid, actor, require_project_access, *, must_be_active=True):
    requirement = c.execute("SELECT * FROM requirements WHERE id=?", (rid,)).fetchone()
    if not requirement:
        raise HTTPException(404, "Requirement not found")
    pid = requirement["project_id"]
    require_project_access(c, pid, actor)
    project = c.execute("SELECT id,tenant_id,status FROM projects WHERE id=? FOR SHARE", (pid,)).fetchone()
    if must_be_active and project["status"] != "ACTIVE":
        raise HTTPException(409, "Project is closed")
    # The requirement lock orders baseline edits, evidence and decisions, and
    # prevents a concurrent task attachment via its foreign key.
    requirement = c.execute("SELECT * FROM requirements WHERE id=? FOR UPDATE", (rid,)).fetchone()
    if not requirement:
        raise HTTPException(404, "Requirement not found")
    return requirement, project


def require_acceptance_reviewer(c, pid, actor, is_admin):
    if actor.get("actor_type") == "AGENT":
        raise HTTPException(403, "Agent cannot approve or reject requirement acceptance")
    if not is_admin(actor):
        role = c.execute("SELECT role FROM project_members WHERE project_id=? AND member_id=?",
            (pid, actor["id"])).fetchone()
        if not role or role["role"] not in ("owner", "manager", "reviewer"):
            raise HTTPException(403, "Reviewer role required")


def current_candidate_basis(c, tenant, pid, rid):
    tasks = c.execute("SELECT id,status FROM tasks WHERE requirement_id=? ORDER BY id", (rid,)).fetchall()
    if len(tasks) != 1:
        return None, ["TASK_COUNT"]
    task = tasks[0]
    if task["status"] != "DONE":
        return None, ["TASK_NOT_DONE"]
    tid = task["id"]
    run = c.execute("""SELECT * FROM workflow_runs WHERE tenant_id=? AND project_id=? AND task_id=?
        ORDER BY started_at DESC,id DESC LIMIT 1""", (tenant, pid, tid)).fetchone()
    if not run:
        return None, ["RUN_NOT_COMPLETED"]
    try:
        enforce_published_run_complete(c, run)
    except HTTPException as exc:
        if exc.status_code != 409:
            raise
        return None, ["RUN_NOT_COMPLETED"]
    artifact = c.execute("""SELECT v.id,v.review_status,a.uri,a.metadata,a.commit_sha
        FROM artifact_versions v JOIN artifacts a ON a.id=v.artifact_id
        WHERE v.tenant_id=? AND v.task_id=? ORDER BY v.version_number DESC LIMIT 1""",
        (tenant, tid)).fetchone()
    if not artifact or artifact["review_status"] != "APPROVED":
        return None, ["ARTIFACT_NOT_APPROVED"]
    delivery = c.execute("""SELECT id,payload FROM events WHERE tenant_id=? AND task_id=?
        AND event_type='task.workflow.transitioned' AND idempotency_key=?""",
        (tenant, tid, f"published-delivery:{run['id']}")).fetchone()
    delivery_data = json.loads(delivery["payload"]) if delivery else {}
    if (delivery_data.get("to_status") != "DONE" or delivery_data.get("workflow_run_id") != run["id"]
            or delivery_data.get("workflow_version_id") != run["workflow_version_id"]
            or delivery_data.get("artifact_version_id") != artifact["id"]):
        return None, ["ARTIFACT_NOT_DELIVERED"]
    try:
        require_confirmed_technical_delivery(c, tid, artifact["id"])
    except HTTPException as exc:
        if exc.status_code != 409:
            raise
        return None, ["TECHNICAL_REVIEW_REQUIRED"]
    try:
        metadata = json.loads(artifact["metadata"] or "{}")
    except (ValueError, TypeError):
        metadata = None
    artifact_sha = metadata.get("artifact_sha256") if isinstance(metadata, dict) else None
    delivery_commit = artifact["commit_sha"]
    if not isinstance(delivery_commit, str) or not re.fullmatch("[0-9a-f]{40}", delivery_commit):
        return None, ["ARTIFACT_COMMIT_MISSING"]
    if (not isinstance(artifact_sha, str) or not re.fullmatch(SHA256_PATTERN, artifact_sha)
            or metadata.get("workflow_run_id", run["id"]) != run["id"]):
        return None, ["ARTIFACT_IDENTITY_MISSING"]
    return {"requirement_id": rid, "project_id": pid, "task_id": tid, "run_id": run["id"],
        "workflow_version_id": run["workflow_version_id"], "workflow_sha256": run["workflow_snapshot_sha256"],
        "delivery_event_id": delivery["id"], "artifact_version_id": artifact["id"],
        "artifact_uri": artifact["uri"], "artifact_sha256": artifact_sha, "delivery_commit_sha": delivery_commit}, []


def versioned_acceptance_view(c, tenant, pid, rid, baseline):
    basis, blockers = current_candidate_basis(c, tenant, pid, rid)
    candidate, basis_sha, evidence_row = None, None, None
    if basis:
        basis_sha = acceptance_digest({"baseline": baseline, "delivery": basis})
        evidence_row = c.execute("""SELECT manifest, generation,imported_by,imported_at
            FROM acceptance_evidence_manifests WHERE tenant_id=? AND project_id=? AND requirement_id=?
                AND baseline_id=? AND basis_sha256=? ORDER BY generation DESC LIMIT 1""",
            (tenant, pid, rid, baseline["id"], basis_sha)).fetchone()
        evidence = evidence_row["manifest"] if evidence_row else []
        # Evidence content is the criterion/source/result/environment and actual
        # bytes. A locator change or repeated attestation is not new content.
        evidence_sha = acceptance_digest([{key: value for key, value in item.items() if key != "uri"}
            for item in evidence]) if evidence else None
        evidence_by_id = {item["criterion_id"]: item for item in evidence}
        if any(evidence_by_id.get(criterion["id"], {}).get("kind") != criterion["evidence_kind"]
                or evidence_by_id.get(criterion["id"], {}).get("result") != "PASS"
                for criterion in baseline["criteria"]):
            blockers.append("EVIDENCE_MISSING")
        candidate = {**basis, "evidence": evidence,
            "evidence_sha256": evidence_sha,
            "evidence_imported_by": evidence_row["imported_by"] if evidence_row else None,
            "evidence_imported_at": evidence_row["imported_at"] if evidence_row else None,
            "snapshot_sha256": acceptance_digest({"basis_sha256": basis_sha, "evidence_sha256": evidence_sha})}
    history = c.execute("""SELECT event_id,baseline_id,snapshot_sha256,decision,decided_by,decided_at
        FROM acceptance_receipts WHERE tenant_id=? AND project_id=? AND requirement_id=?
        ORDER BY decided_at DESC,event_id DESC LIMIT 20""", (tenant, pid, rid)).fetchall()
    receipt = next((dict(row) for row in history if candidate
        and row["snapshot_sha256"] == candidate["snapshot_sha256"] and row["decision"] == "APPROVE"), None)
    return {"baseline": baseline, "candidate": candidate, "blockers": blockers, "receipt": receipt,
        "recent_decisions": [dict(row) for row in history]}, basis_sha, evidence_row


def protect_accepted_pilot_task(c, task_id):
    # Call after acquiring the task lock, shared with QA decisions.
    if c.execute("""SELECT 1 FROM tasks t JOIN requirements r ON r.id=t.requirement_id
        JOIN acceptance_baselines b ON b.requirement_id=r.id AND b.project_id=r.project_id
        WHERE t.id=? AND r.status='ACCEPTED' LIMIT 1""", (task_id,)).fetchone():
        raise HTTPException(409, "This pilot delivery was signed. Create a new requirement for a new delivery.")


def verify_versioned_decision(c, tenant, pid, requirement, baseline, body, actor):
    rid = requirement["id"]
    # Existing artifact submission, review and Run restart use this same task lock.
    c.execute("SELECT id FROM tasks WHERE requirement_id=? ORDER BY id FOR UPDATE", (rid,)).fetchall()
    view, _, _ = versioned_acceptance_view(c, tenant, pid, rid, baseline)
    candidate = view["candidate"]
    if not candidate or body.snapshot_sha256 != candidate["snapshot_sha256"]:
        raise HTTPException(409, detail={"message": "Acceptance snapshot changed or is unavailable",
            "blockers": view["blockers"]})
    selected = sorted(body.verified_criterion_ids)
    allowed = {item["id"] for item in baseline["criteria"]}
    if len(selected) != len(set(selected)) or not set(selected).issubset(allowed):
        raise HTTPException(422, "Verified criterion IDs must be unique and present in the locked baseline")
    request_sha = acceptance_digest({"actor": actor["id"], "decision": body.decision,
        "comment": body.comment, "criteria": selected})
    prior = c.execute("""SELECT event_id,decided_at,request_sha256 FROM acceptance_receipts
        WHERE tenant_id=? AND project_id=? AND requirement_id=? AND snapshot_sha256=? AND decision=?""",
        (tenant, pid, rid, body.snapshot_sha256, body.decision)).fetchone()
    if prior:
        if prior["request_sha256"] != request_sha:
            raise HTTPException(409, "A decision for this snapshot is already on record")
        return view, request_sha, dict(prior)
    if requirement["status"] == "ACCEPTED":
        raise HTTPException(409, "Requirement is already accepted")
    if body.decision == "APPROVE":
        expected = sorted(item["id"] for item in baseline["criteria"])
        if selected != expected:
            raise HTTPException(409, "Every versioned acceptance criterion must be explicitly verified")
        if view["blockers"]:
            raise HTTPException(409, detail={"message": "Required evidence is missing or did not pass",
                "blockers": view["blockers"]})
        if c.execute("""SELECT 1 FROM acceptance_receipts
            WHERE tenant_id=? AND project_id=? AND requirement_id=? AND snapshot_sha256=? AND decision='REJECT'""",
            (tenant, pid, rid, body.snapshot_sha256)).fetchone():
            raise HTTPException(409, "Refresh the evidence or baseline after a rejected snapshot")
    return view, request_sha, None


def register_versioned_acceptance_routes(app, conn, actor, require_project_access, is_admin, event, now):
    @app.post("/api/v1/requirements/{rid}/acceptance-baseline")
    def confirm_acceptance_baseline(rid: str, body: AcceptanceBaselineIn, authorization: str = Header(None)):
        member = actor(authorization)
        with conn() as c:
            req, project = lock_acceptance_requirement(c, rid, member, require_project_access)
            pid, tenant = project["id"], project["tenant_id"]
            require_project_access(c, pid, member, write=True)
            if req["status"] == "ACCEPTED":
                raise HTTPException(409, "An accepted requirement cannot opt in or replace its baseline")
            manifest = body.model_dump()
            previous = current_baseline(c, tenant, pid, rid)
            if previous and all(previous[field] == value for field, value in manifest.items()):
                return previous
            if c.execute("SELECT COUNT(*) n FROM tasks WHERE requirement_id=?", (rid,)).fetchone()["n"] > 1:
                raise HTTPException(409, "The pilot supports exactly one delivery task per requirement")
            stamp, baseline_id = now(), "acb_" + uuid4().hex
            generation = previous["generation"] + 1 if previous else 1
            c.execute("""INSERT INTO acceptance_baselines
                (id,tenant_id,project_id,requirement_id,generation,manifest,confirmed_by,confirmed_at)
                VALUES(?,?,?,?,?,?::jsonb,?,?)""",
                (baseline_id, tenant, pid, rid, generation, json.dumps(manifest), member["id"], stamp))
            event(c, "requirement.acceptance.baseline_confirmed", member["id"], None, {
                "project_id": pid, "requirement_id": rid, "baseline_id": baseline_id,
                "manifest_sha256": acceptance_digest(manifest), "generation": generation}, tenant_override=tenant)
            return {**manifest, "id": baseline_id, "generation": generation,
                "confirmed_by": member["id"], "confirmed_at": stamp}

    @app.get("/api/v1/requirements/{rid}/acceptance-receipts/{event_id}")
    def get_acceptance_receipt(rid: str, event_id: str, authorization: str = Header(None)):
        member = actor(authorization)
        if member.get("actor_type") == "AGENT":
            raise HTTPException(403, "Human project membership required")
        with conn() as c:
            req = c.execute("SELECT project_id FROM requirements WHERE id=?", (rid,)).fetchone()
            if not req:
                raise HTTPException(404, "Requirement not found")
            pid = req["project_id"]
            require_project_access(c, pid, member)
            tenant = c.execute("SELECT tenant_id FROM projects WHERE id=?", (pid,)).fetchone()["tenant_id"]
            record = c.execute("""SELECT event_id,baseline_id,snapshot_sha256,decision,decided_by,decided_at,snapshot
                FROM acceptance_receipts WHERE tenant_id=? AND project_id=? AND requirement_id=? AND event_id=?""",
                (tenant, pid, rid, event_id)).fetchone()
            if not record:
                raise HTTPException(404, "Acceptance receipt not found")
            return dict(record)

    @app.post("/api/v1/requirements/{rid}/acceptance-evidence")
    def import_acceptance_evidence(rid: str, body: AcceptanceEvidenceIn, authorization: str = Header(None)):
        member = actor(authorization)
        with conn() as c:
            req, project = lock_acceptance_requirement(c, rid, member, require_project_access)
            pid, tenant = project["id"], project["tenant_id"]
            require_acceptance_reviewer(c, pid, member, is_admin)
            baseline = current_baseline(c, tenant, pid, rid)
            if not baseline or req["status"] == "ACCEPTED":
                raise HTTPException(409, "Evidence can only be imported for an open versioned acceptance")
            c.execute("SELECT id FROM tasks WHERE requirement_id=? ORDER BY id FOR UPDATE", (rid,)).fetchall()
            view, basis_sha, previous = versioned_acceptance_view(c, tenant, pid, rid, baseline)
            if not view["candidate"] or view["candidate"]["snapshot_sha256"] != body.snapshot_sha256:
                raise HTTPException(409, "Acceptance snapshot changed or is unavailable")
            permitted = {item["id"]: item["evidence_kind"] for item in baseline["criteria"]}
            if any(permitted.get(item.criterion_id) != item.kind for item in body.evidence):
                raise HTTPException(422, "Evidence kind must match the criterion (simulation cannot attest a device)")
            manifest = sorted((item.model_dump() for item in body.evidence), key=lambda item: item["criterion_id"])
            if previous and manifest == previous["manifest"]:
                return view
            stamp = now()
            generation = previous["generation"] + 1 if previous else 1
            c.execute("""INSERT INTO acceptance_evidence_manifests
                (tenant_id,project_id,requirement_id,baseline_id,basis_sha256,generation,manifest,imported_by,imported_at)
                VALUES (?,?,?,?,?,?,?::jsonb,?,?)""",
                (tenant, pid, rid, baseline["id"], basis_sha, generation, json.dumps(manifest), member["id"], stamp))
            event(c, "requirement.acceptance.evidence_imported", member["id"], view["candidate"]["task_id"], {
                "project_id": pid, "requirement_id": rid, "baseline_id": baseline["id"],
                "basis_sha256": basis_sha, "manifest_sha256": acceptance_digest(manifest),
                "generation": generation}, tenant_override=tenant)
            return versioned_acceptance_view(c, tenant, pid, rid, baseline)[0]
