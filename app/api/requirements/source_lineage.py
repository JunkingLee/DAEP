"""Read the exact formal requirement conversion; never search by text or newest analysis."""


def source_lineage(c, req, member):
    if member.get("actor_type") != "MEMBER":
        return None
    # Report access is checked by the caller. Additionally match the scope of the
    # original intake/analysis views: human, in scope, and analysis available.
    row = c.execute("""SELECT p.status AS project_status,p.tenant_id,
        l.analysis_id AS linked,a.id AS aid,a.title AS atitle,a.version,a.author_type,
        root.id AS root_id,v.id AS review_id,v.reviewer_member_id,v.created_at AS reviewed_at,
        i.id AS intake_id,i.title AS ititle,i.created_at AS intake_at
        FROM requirements r JOIN projects p ON p.id=r.project_id
        LEFT JOIN requirement_analysis_links l ON l.project_id=p.id AND l.tenant_id=p.tenant_id
          AND l.requirement_id=r.id
        LEFT JOIN requirement_analyses a ON a.id=l.analysis_id AND a.project_id=l.project_id
          AND a.tenant_id=l.tenant_id AND a.version=l.analysis_version AND a.status='CONVERTED'
        LEFT JOIN requirement_analysis_reviews v ON v.id=l.review_id AND v.analysis_id=a.id
          AND v.tenant_id=l.tenant_id AND v.project_id=l.project_id AND v.requirement_id=r.id
          AND v.analysis_version=a.version AND v.decision='APPROVE'
        LEFT JOIN requirement_analyses root ON root.id=COALESCE(a.root_analysis_id,a.id)
          AND root.project_id=a.project_id AND root.tenant_id=a.tenant_id AND root.version=1
          AND root.supersedes_analysis_id IS NULL
        LEFT JOIN requirement_intakes i ON i.analysis_id=root.id AND i.project_id=root.project_id
          AND i.tenant_id=root.tenant_id AND i.status='ANALYZED'
        WHERE r.id=? AND p.id=? AND p.status='ACTIVE'
          AND (p.tenant_id=? OR ?)""", (req["id"], req["project_id"], member.get("tenant_id"),
        member.get("role") == "admin" and member.get("tenant_id") == "tenant-default")).fetchone()
    if not row:
        return None
    if not row["linked"]:
        # There is no historical "direct create" event; absence is not proof.
        return {"state": "UNLINKED"}
    if not all(row[k] for k in ("aid", "root_id", "review_id", "reviewer_member_id", "reviewed_at")):
        return {"state": "UNKNOWN"}
    value = {
        "state": "ANALYSIS_REVIEWED",
        "analysis": {"id": row["aid"], "title": row["atitle"], "version": row["version"],
                     "author_type": row["author_type"]},
        "review": {"id": row["review_id"], "decision": "APPROVE",
                   "reviewer_member_id": row["reviewer_member_id"], "decided_at": row["reviewed_at"]},
    }
    if row["intake_id"]:
        value.update(state="INTAKE_REVIEWED",
                     intake={"id": row["intake_id"], "title": row["ititle"], "created_at": row["intake_at"]})
    return value
