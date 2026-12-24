"""Read-only independent QA work and immutable, explicitly addressed decision history."""
import json
from fastapi import Header, HTTPException, Query, Response


def register_qa_decisions(app, conn, actor, require_project_access, is_admin, report):
    def scope(c, pid, member):
        c.commit()
        c.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        if member.get("actor_type") != "MEMBER":
            raise HTTPException(403, "Human QA reviewer required")
        require_project_access(c, pid, member)
        role = c.execute("SELECT role FROM project_members WHERE project_id=? AND member_id=?",
                         (pid, member["id"])).fetchone()
        if not is_admin(member) and (not role or role["role"] not in ("owner","manager","reviewer")):
            raise HTTPException(403, "Reviewer role required")
        return c.execute("SELECT tenant_id,status FROM projects WHERE id=?", (pid,)).fetchone()

    def project_row(c, project, req, event_id=None):
        pid, rid = req["project_id"], req["id"]
        data = report(c, req)
        sql = """SELECT id,event_type,payload,created_at FROM events WHERE tenant_id=?
            AND task_id IS NULL AND actor_member_id IS NOT NULL AND payload::jsonb->>'actor_type'='MEMBER'
            AND ((event_type='requirement.acceptance.approve' AND payload::jsonb->>'decision'='APPROVE' AND payload::jsonb->>'status'='ACCEPTED')
                 OR (event_type='requirement.acceptance.reject' AND payload::jsonb->>'decision'='REJECT' AND payload::jsonb->>'status'='OPEN'))
            AND event_type IN ('requirement.acceptance.approve','requirement.acceptance.reject')
            AND payload::jsonb->>'project_id'=? AND payload::jsonb->>'requirement_id'=?"""
        args = [project["tenant_id"], pid, rid]
        if event_id is not None:
            sql += " AND id=?"
            args.append(event_id)
        row = c.execute(sql + " ORDER BY created_at DESC,id DESC LIMIT 1", tuple(args)).fetchone()
        decision = None
        if row:
            p = json.loads(row["payload"])
            versions = {x["id"]:x["latest_artifact_version"]["id"] for x in data["tasks"] if x["latest_artifact_version"]}
            task_ids = p.get("task_ids")
            criteria = p.get("acceptance_criteria")
            artifacts = p.get("artifact_versions")
            # Only a structurally complete prior rejection can prove a changed
            # set of submitted evidence. Incomplete historical payloads cannot
            # manufacture a new pending decision.
            valid = (
                isinstance(task_ids, list) and all(isinstance(x, str) and x for x in task_ids)
                and len(set(task_ids)) == len(task_ids)
                and isinstance(criteria, list) and all(isinstance(x, str) for x in criteria)
                and isinstance(artifacts, list)
                and all(isinstance(x, dict) and isinstance(x.get("task_id"), str)
                        and x["task_id"] in task_ids and isinstance(x.get("artifact_version_id"), str)
                        and bool(x["artifact_version_id"]) for x in artifacts)
            )
            recorded = {x["task_id"]:x["artifact_version_id"] for x in artifacts} if valid else {}
            valid = valid and len(recorded) == len(artifacts)
            changed = valid and (
                set(task_ids) != {x["id"] for x in data["tasks"]}
                or versions != recorded
                or criteria != [x["text"] for x in data["acceptance_criteria"]]
            )
            reopened = (not event_id and project["status"] == "ACTIVE" and req["status"] != "ACCEPTED"
                        and p["decision"] == "REJECT" and data["ready_for_acceptance"] and changed)
            if not reopened:
                decision = {"event_id":row["id"],"decision":p["decision"],"decided_at":row["created_at"]}
        if event_id is not None and not decision:
            raise HTTPException(404,"QA decision not found")
        ready = data["ready_for_acceptance"]
        state = ("DECIDED" if decision and (event_id or project["status"]=="ACTIVE") else "READ_ONLY" if project["status"]!="ACTIVE" or req["status"]=="ACCEPTED"
                 else "PENDING" if ready else "NOT_READY")
        return {"project_id":pid,"requirement_id":rid,"title":req["title"],"state":state,
                "ready_for_acceptance":state=="PENDING","decision":decision}

    @app.get("/api/v1/projects/{pid}/qa-decisions")
    def queue(pid:str,response:Response,limit:int=Query(40,ge=1,le=100),offset:int=Query(0,ge=0),authorization:str=Header(None)):
        response.headers["Cache-Control"]="private, no-store"
        member=actor(authorization)
        with conn() as c:
            project=scope(c,pid,member)
            rows=c.execute("SELECT * FROM requirements WHERE project_id=? ORDER BY created_at DESC,id LIMIT ? OFFSET ?",(pid,limit+1,offset)).fetchall()
            more=len(rows)>limit
            return {"project_id":pid,"items":[item for r in rows[:limit] if (item:=project_row(c,project,r))["state"] in ("PENDING","DECIDED")],
                    "has_more":more,"next_offset":offset+limit if more else None}

    @app.get("/api/v1/projects/{pid}/qa-decisions/{rid}")
    def one(pid:str,rid:str,response:Response,event_id:str|None=None,authorization:str=Header(None)):
        response.headers["Cache-Control"]="private, no-store"
        member=actor(authorization)
        with conn() as c:
            project=scope(c,pid,member)
            req=c.execute("SELECT * FROM requirements WHERE project_id=? AND id=?",(pid,rid)).fetchone()
            if not req: raise HTTPException(404,"Requirement not found")
            return project_row(c,project,req,event_id)
