"""A narrow view of the bound, human technical decision, not a QA or delivery decision."""
import json


def technical_receipt(c, run, requirement_id, version_id, number):
    # Caller is authorized for this Task review and supplies only the preflight
    # candidate or its signed delivery. Missing/stale/ambiguous data is unknown.
    rows = c.execute("""SELECT e.id,e.actor_member_id,e.payload,v.reviewed_at
        FROM events e JOIN artifact_versions v ON v.tenant_id=e.tenant_id AND v.task_id=e.task_id
          AND v.id=e.payload::jsonb->>'artifact_version_id' AND v.reviewed_by_member_id=e.actor_member_id
        JOIN artifacts ar ON ar.id=v.artifact_id AND ar.tenant_id=v.tenant_id AND ar.task_id=v.task_id
          AND ar.id=e.payload::jsonb->>'artifact_id'
        JOIN tasks t ON t.id=v.task_id JOIN requirements r ON r.id=t.requirement_id
        JOIN projects p ON p.id=r.project_id AND p.tenant_id=e.tenant_id
        WHERE e.tenant_id=? AND p.id=? AND r.id=? AND e.task_id=? AND e.event_type='artifact.version.reviewed'
          AND v.id=? AND v.version_number=? AND v.review_status='APPROVED'
          AND e.payload::jsonb->>'workflow_run_id'=? LIMIT 2""", (run["tenant_id"], run["project_id"],
        requirement_id, run["task_id"], version_id, number, run["id"])).fetchall()
    if len(rows) != 1:
        return None
    row = rows[0]
    data = json.loads(row["payload"])
    check = data.get("technical_acceptance") if isinstance(data, dict) else None
    if not isinstance(check, dict) or not row["actor_member_id"] or not row["reviewed_at"]:
        return None
    if (data.get("actor_type"), data.get("decision"), data.get("review_status"), data.get("version_number"),
        check.get("scope_state"), check.get("requirement_id"), check.get("run_id"), check.get("artifact_version_id")
    ) != ("MEMBER", "APPROVE", "APPROVED", number, "SCOPED", requirement_id, run["id"], version_id):
        return None
    manifest = check.get("submission")
    ids = check.get("confirmed_criterion_ids")
    applicable = check.get("applicable_criterion_ids")
    if (not isinstance(manifest, dict) or not isinstance(ids, list) or not ids
            or not all(isinstance(i, str) and i.strip() for i in ids) or len(ids) != len(set(ids))
            or not isinstance(applicable, list) or not all(isinstance(i, str) for i in applicable)
            or sorted(applicable) != sorted(ids) or check.get("blockers") != []
            or not check.get("scope_sha256") or not check.get("baseline_sha256")
            or any(manifest.get(k) != check[k] for k in ("requirement_id","run_id","artifact_version_id",
                                                        "scope_sha256","baseline_sha256"))
            or not run["workflow_version_id"] or not run["workflow_snapshot_sha256"]
            or (manifest.get("workflow_version_id"), manifest.get("workflow_sha256")) !=
               (run["workflow_version_id"], run["workflow_snapshot_sha256"])):
        return None
    return {"event_id": row["id"], "decision": "APPROVE", "reviewer_member_id": row["actor_member_id"],
            "reviewed_at": row["reviewed_at"], "artifact_version_id": version_id,
            "artifact_version_number": number, "run_id": run["id"], "confirmed_criterion_ids": ids}
