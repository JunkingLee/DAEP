"""Requirement analysis review boundary and idempotent formal Requirement creation."""
from __future__ import annotations
import json
import uuid
from fastapi import Header, HTTPException
from pydantic import BaseModel, Field


class RequirementAnalysisIn(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    description: str = Field(min_length=1, max_length=10000)
    acceptance_criteria: list[str] = Field(default_factory=list, max_length=100)
    business_context: str = Field(default="", max_length=8000)
    scenarios: list[str] = Field(default_factory=list, max_length=50)
    scope: list[str] = Field(default_factory=list, max_length=50)
    risks: list[str] = Field(default_factory=list, max_length=50)
    source_reference: str = Field(default="", max_length=2048)
    supersedes_analysis_id: str | None = Field(default=None, min_length=1, max_length=80)


class RequirementAnalysisReviewIn(BaseModel):
    decision: str = Field(pattern="^(APPROVE|REJECT|CHANGES_REQUESTED)$")
    comment: str = Field(default="", max_length=4000)


def ensure_requirement_analysis_schema(conn_factory):
    with conn_factory() as c:
        c.execute("""CREATE TABLE IF NOT EXISTS requirement_analyses (
            id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL, project_id TEXT NOT NULL,
            title TEXT NOT NULL, description TEXT NOT NULL, acceptance_criteria_json TEXT NOT NULL,
            business_context TEXT NOT NULL, scenarios_json TEXT NOT NULL, scope_json TEXT NOT NULL,
            risks_json TEXT NOT NULL, source_reference TEXT NOT NULL,
            author_type TEXT NOT NULL, author_member_id TEXT, author_agent_id TEXT,
            status TEXT NOT NULL CHECK(status IN ('SUBMITTED','APPROVED','REJECTED','CHANGES_REQUESTED','CONVERTED')),
            version INTEGER NOT NULL DEFAULT 1, root_analysis_id TEXT, supersedes_analysis_id TEXT,
            created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
            UNIQUE(tenant_id,id)
        )""")
        columns = {r["name"] for r in c.execute("PRAGMA table_info(requirement_analyses)").fetchall()}
        if "root_analysis_id" not in columns:
            c.execute("ALTER TABLE requirement_analyses ADD COLUMN root_analysis_id TEXT")
        if "supersedes_analysis_id" not in columns:
            c.execute("ALTER TABLE requirement_analyses ADD COLUMN supersedes_analysis_id TEXT")
        c.execute("UPDATE requirement_analyses SET root_analysis_id=id WHERE root_analysis_id IS NULL OR root_analysis_id=''")
        c.execute("CREATE UNIQUE INDEX IF NOT EXISTS uq_requirement_analysis_revision ON requirement_analyses(tenant_id,root_analysis_id,version)")
        c.execute("CREATE UNIQUE INDEX IF NOT EXISTS uq_requirement_analysis_successor ON requirement_analyses(tenant_id,supersedes_analysis_id) WHERE supersedes_analysis_id IS NOT NULL")
        c.execute("""CREATE INDEX IF NOT EXISTS idx_requirement_analyses_project
            ON requirement_analyses(tenant_id,project_id,status,created_at DESC)""")
        c.execute("""CREATE TABLE IF NOT EXISTS requirement_analysis_reviews (
            id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL, project_id TEXT NOT NULL,
            analysis_id TEXT NOT NULL, analysis_version INTEGER NOT NULL,
            reviewer_member_id TEXT NOT NULL, decision TEXT NOT NULL,
            comment TEXT NOT NULL DEFAULT '', requirement_id TEXT,
            created_at TEXT NOT NULL
        )""")
        c.execute("""CREATE TABLE IF NOT EXISTS requirement_analysis_links (
            analysis_id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL, project_id TEXT NOT NULL,
            requirement_id TEXT NOT NULL UNIQUE, analysis_version INTEGER NOT NULL,
            review_id TEXT NOT NULL, created_at TEXT NOT NULL
        )""")
        c.execute("""CREATE INDEX IF NOT EXISTS idx_requirement_analysis_reviews
            ON requirement_analysis_reviews(tenant_id,analysis_id,created_at)""")


def register_requirement_analysis_routes(app, conn, actor, require_project_access, event, now):
    def project(c, pid, current):
        require_project_access(c, pid, current)
        row = c.execute("SELECT tenant_id,status FROM projects WHERE id=?", (pid,)).fetchone()
        if not row or row["tenant_id"] != current.get("tenant_id") and not (
            current.get("role") == "admin" and current.get("tenant_id") == "tenant-default"
        ):
            raise HTTPException(404, "Project not found")
        if row["status"] == "CLOSED": raise HTTPException(409, "Project is closed")
        return row["tenant_id"]

    def public(row):
        d = dict(row)
        for key, target in (("acceptance_criteria_json","acceptance_criteria"),
                            ("scenarios_json","scenarios"),("scope_json","scope"),("risks_json","risks")):
            d[target] = json.loads(d.pop(key) or "[]")
        return d

    @app.post("/api/v1/projects/{project_id}/requirement-analyses")
    def create_analysis(project_id: str, body: RequirementAnalysisIn,
                        authorization: str = Header(None)):
        current = actor(authorization)
        if current.get("actor_type") not in ("MEMBER","AGENT"):
            raise HTTPException(403,"Authenticated project actor required")
        analysis_id = "rqa_" + uuid.uuid4().hex[:16]
        stamp = now()
        with conn() as c:
            tenant_id = project(c,project_id,current)
            if current.get("actor_type") == "AGENT":
                # An Agent may submit analysis only through its own project binding.
                binding=c.execute("""SELECT 1 FROM agent_project_bindings
                    WHERE agent_id=? AND project_id=? AND tenant_id=? AND status='ACTIVE'""",
                    (current.get("agent_id"),project_id,tenant_id)).fetchone()
                if not binding: raise HTTPException(403,"Active Agent project binding required")
            else:
                role = c.execute("SELECT role,work_function FROM project_members WHERE project_id=? AND member_id=?",
                                 (project_id,current["id"])).fetchone()
                if not role and not (current.get("role") == "admin" and current.get("tenant_id") == "tenant-default"):
                    raise HTTPException(403,"Project membership required")
            root_analysis_id = analysis_id
            supersedes_analysis_id = body.supersedes_analysis_id
            revision_no = 1
            if supersedes_analysis_id:
                parent = c.execute("""SELECT id,tenant_id,project_id,status,version,root_analysis_id
                    FROM requirement_analyses WHERE tenant_id=? AND project_id=? AND id=?""",
                    (tenant_id,project_id,supersedes_analysis_id)).fetchone()
                if not parent:
                    raise HTTPException(404,"Previous requirement analysis not found")
                if parent["status"] != "CHANGES_REQUESTED":
                    raise HTTPException(409,"Only an analysis returned for changes can be resubmitted")
                successor = c.execute("SELECT id FROM requirement_analyses WHERE tenant_id=? AND supersedes_analysis_id=?",
                                      (tenant_id,supersedes_analysis_id)).fetchone()
                if successor:
                    raise HTTPException(409,"A newer revision has already been submitted")
                root_analysis_id = parent["root_analysis_id"] or parent["id"]
                revision_no = int(parent["version"]) + 1
            try:
                c.execute("""INSERT INTO requirement_analyses
                    (id,tenant_id,project_id,title,description,acceptance_criteria_json,business_context,
                     scenarios_json,scope_json,risks_json,source_reference,author_type,author_member_id,
                     author_agent_id,status,version,root_analysis_id,supersedes_analysis_id,created_at,updated_at)
                    VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (analysis_id,tenant_id,project_id,body.title,body.description,
                     json.dumps(body.acceptance_criteria,ensure_ascii=False),body.business_context,
                     json.dumps(body.scenarios,ensure_ascii=False),json.dumps(body.scope,ensure_ascii=False),
                     json.dumps(body.risks,ensure_ascii=False),body.source_reference,current.get("actor_type"),
                     current["id"] if current.get("actor_type")=="MEMBER" else None,
                     current.get("agent_id"),"SUBMITTED",revision_no,root_analysis_id,
                     supersedes_analysis_id,stamp,stamp))
            except Exception as exc:
                if exc.__class__.__name__ in ("IntegrityError","UniqueViolation"):
                    raise HTTPException(409,"A competing revision has already been submitted") from exc
                raise
            event(c,"requirement.analysis.submitted",current["id"],None,
                  {"project_id":project_id,"analysis_id":analysis_id,"author_type":current.get("actor_type"),
                   "version":revision_no,"root_analysis_id":root_analysis_id,
                   "supersedes_analysis_id":supersedes_analysis_id},tenant_override=tenant_id)
            return {"id":analysis_id,"project_id":project_id,"status":"SUBMITTED","version":revision_no,
                    "root_analysis_id":root_analysis_id,"supersedes_analysis_id":supersedes_analysis_id,"created_at":stamp}

    @app.get("/api/v1/projects/{project_id}/requirement-analyses")
    def list_analyses(project_id: str, status: str = "", limit: int = 50, offset: int = 0,
                      authorization: str = Header(None)):
        current = actor(authorization)
        if limit < 1 or limit > 100 or offset < 0: raise HTTPException(422,"Invalid pagination")
        with conn() as c:
            tenant_id = project(c,project_id,current)
            clauses = ["a.tenant_id=?","a.project_id=?"]; args=[tenant_id,project_id]
            if status:
                if status not in ("SUBMITTED","APPROVED","REJECTED","CHANGES_REQUESTED","CONVERTED"):
                    raise HTTPException(422,"Unsupported analysis status")
                clauses.append("a.status=?"); args.append(status)
            where=" AND ".join(clauses)
            total=c.execute(f"SELECT COUNT(*) AS n FROM requirement_analyses a WHERE {where}",tuple(args)).fetchone()["n"]
            rows=c.execute(f"""SELECT a.*,l.requirement_id FROM requirement_analyses a
                LEFT JOIN requirement_analysis_links l ON l.analysis_id=a.id
                WHERE {where} ORDER BY a.created_at DESC,a.id LIMIT ? OFFSET ?""",
                tuple(args)+(limit,offset)).fetchall()
            return {"project_id":project_id,"items":[public(x) for x in rows],
                    "total":total,"limit":limit,"offset":offset}

    @app.get("/api/v1/projects/{project_id}/requirement-analyses/{analysis_id}")
    def get_analysis(project_id: str, analysis_id: str, authorization: str = Header(None)):
        current=actor(authorization)
        with conn() as c:
            tenant_id=project(c,project_id,current)
            row=c.execute("""SELECT a.*,l.requirement_id FROM requirement_analyses a
                LEFT JOIN requirement_analysis_links l ON l.analysis_id=a.id
                WHERE a.tenant_id=? AND a.project_id=? AND a.id=?""",
                (tenant_id,project_id,analysis_id)).fetchone()
            if not row: raise HTTPException(404,"Requirement analysis not found")
            reviews=c.execute("""SELECT id,analysis_version,reviewer_member_id,decision,comment,
                requirement_id,created_at FROM requirement_analysis_reviews
                WHERE tenant_id=? AND analysis_id=? ORDER BY created_at,id""",
                (tenant_id,analysis_id)).fetchall()
            result=public(row); result["reviews"]=[dict(x) for x in reviews]
            return result

    @app.post("/api/v1/projects/{project_id}/requirement-analyses/{analysis_id}/review")
    def review_analysis(project_id: str, analysis_id: str, body: RequirementAnalysisReviewIn,
                        authorization: str = Header(None)):
        current=actor(authorization)
        if current.get("actor_type") != "MEMBER":
            raise HTTPException(403,"Human review is required")
        stamp=now()
        with conn() as c:
            tenant_id=project(c,project_id,current)
            role=c.execute("SELECT role,work_function FROM project_members WHERE project_id=? AND member_id=?",
                           (project_id,current["id"])).fetchone()
            if not (current.get("role")=="admin" and current.get("tenant_id")=="tenant-default") and (
                not role or (role["role"] not in ("owner","manager","reviewer") and role["work_function"]!="product")
            ):
                raise HTTPException(403,"Project reviewer, manager, owner, or product role required")
            row=c.execute("""SELECT * FROM requirement_analyses
                WHERE tenant_id=? AND project_id=? AND id=?""",(tenant_id,project_id,analysis_id)).fetchone()
            if not row: raise HTTPException(404,"Requirement analysis not found")
            linked=c.execute("SELECT requirement_id FROM requirement_analysis_links WHERE analysis_id=?",(analysis_id,)).fetchone()
            if linked: raise HTTPException(409,detail={"message":"Formal Requirement already created","requirement_id":linked["requirement_id"]})
            if row["status"] in ("APPROVED","CONVERTED","REJECTED","CHANGES_REQUESTED"):
                raise HTTPException(409,"This analysis version has already received a decision; submit a new analysis version for another review")
            review_id="rqar_"+uuid.uuid4().hex[:16]
            requirement_id=None
            if body.decision=="APPROVE":
                requirement_id="req_"+uuid.uuid4().hex[:12]
                c.execute("""INSERT INTO requirements(id,project_id,title,description,acceptance_criteria,status,created_at)
                    VALUES(?,?,?,?,?,?,?)""",
                    (requirement_id,project_id,row["title"],row["description"],row["acceptance_criteria_json"],"OPEN",stamp))
                c.execute("""INSERT INTO requirement_analysis_links
                    (analysis_id,tenant_id,project_id,requirement_id,analysis_version,review_id,created_at)
                    VALUES(?,?,?,?,?,?,?)""",
                    (analysis_id,tenant_id,project_id,requirement_id,row["version"],review_id,stamp))
            status={"APPROVE":"CONVERTED","REJECT":"REJECTED","CHANGES_REQUESTED":"CHANGES_REQUESTED"}[body.decision]
            c.execute("UPDATE requirement_analyses SET status=?,updated_at=? WHERE id=? AND tenant_id=?",
                      (status,stamp,analysis_id,tenant_id))
            c.execute("""INSERT INTO requirement_analysis_reviews
                (id,tenant_id,project_id,analysis_id,analysis_version,reviewer_member_id,decision,comment,requirement_id,created_at)
                VALUES(?,?,?,?,?,?,?,?,?,?)""",
                (review_id,tenant_id,project_id,analysis_id,row["version"],current["id"],body.decision,
                 body.comment,requirement_id,stamp))
            event(c,"requirement.analysis.reviewed",current["id"],None,
                  {"project_id":project_id,"analysis_id":analysis_id,"analysis_version":row["version"],
                   "decision":body.decision,"review_id":review_id,"requirement_id":requirement_id},
                  tenant_override=tenant_id)
            if requirement_id:
                event(c,"requirement.created_from_analysis",current["id"],None,
                      {"project_id":project_id,"analysis_id":analysis_id,"review_id":review_id,
                       "requirement_id":requirement_id},tenant_override=tenant_id)
            return {"analysis_id":analysis_id,"status":status,"decision":body.decision,
                    "review_id":review_id,"requirement_id":requirement_id,
                    "created_at":stamp,"creation_mode":"SYSTEM" if requirement_id else None}
