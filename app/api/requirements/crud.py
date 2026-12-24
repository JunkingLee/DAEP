"""Requirement CRUD and acceptance decision API routes."""
from __future__ import annotations
import json
import uuid
from fastapi import Header, HTTPException
from app.core.schemas import RequirementAcceptanceIn, RequirementIn

def register_requirement_crud_routes(
    app, conn, actor, require_project_access, require_project_planning_access,
    is_admin, evaluate_task_quality_for_stage, enforce_task_risk_resolution, event, now,
):
    @app.get('/api/v1/requirements/{rid}/acceptance-report')
    def requirement_acceptance_report(rid:str,authorization:str=Header(None)):
        a=actor(authorization)
        with conn() as c:
            req=c.execute('SELECT * FROM requirements WHERE id=?',(rid,)).fetchone()
            if not req: raise HTTPException(404,'Requirement not found')
            require_project_access(c,req['project_id'],a)
            result = build_report(c, req)
            from .source_lineage import source_lineage
            source = source_lineage(c, req, a)
            if source is not None:
                result["source_lineage"] = source
            return result

    def build_report(c, req):
        rid=req['id']
        criteria=json.loads(req['acceptance_criteria'] or '[]')
        tasks=c.execute("SELECT t.id,t.title,t.status,t.progress,t.updated_at,(SELECT COUNT(*) FROM artifacts ar WHERE ar.task_id=t.id) AS artifact_count FROM tasks t WHERE t.requirement_id=? ORDER BY t.created_at,t.id",(rid,)).fetchall()
        items=[]
        for raw in tasks:
            item=dict(raw)
            latest=c.execute("""SELECT v.id,v.version_number,v.review_status,v.review_comment,v.reviewed_at,
                a.id AS artifact_id,a.artifact_type,a.uri,a.commit_sha
                FROM artifact_versions v JOIN artifacts a ON a.id=v.artifact_id
                WHERE v.task_id=? ORDER BY v.version_number DESC LIMIT 1""",(item['id'],)).fetchone()
            item['latest_artifact_version']=dict(latest) if latest else None
            item['latest_artifact_review_status']=latest['review_status'] if latest else None
            items.append(item)
        missing=[x['id'] for x in items if x['status']!='DONE' or x['artifact_count']<1]
        missing_versions=[x['id'] for x in items if not x['latest_artifact_version'] or x['latest_artifact_review_status']!='APPROVED']
        quality_blockers=[]; risk_blockers=[]
        for item in items:
            stage_quality=evaluate_task_quality_for_stage(c,item['id'],'ACCEPTANCE')
            if stage_quality['blocked']:
                quality_blockers.append(stage_quality)
            risk_rows=c.execute("""SELECT id,status,severity,title,quality_check_key
                FROM project_risk_events WHERE task_id=? AND status NOT IN ('RESOLVED','DISMISSED')
                ORDER BY CASE severity WHEN 'CRITICAL' THEN 0 WHEN 'HIGH' THEN 1 WHEN 'MEDIUM' THEN 2 ELSE 3 END""",(item['id'],)).fetchall()
            if risk_rows:
                risk_blockers.append({'task_id':item['id'],'risks':[dict(x) for x in risk_rows]})
        return {'requirement_id':rid,'project_id':req['project_id'],'title':req['title'],'status':req['status'],
            'acceptance_criteria':[{'index':i,'text':v} for i,v in enumerate(criteria)],'task_count':len(items),
            'tasks':items,'all_tasks_done':bool(items) and all(x['status']=='DONE' for x in items),
            'missing_delivery_evidence_task_ids':missing,'missing_artifact_version_task_ids':missing_versions,
            'quality_blockers':quality_blockers,'risk_blockers':risk_blockers,
            'ready_for_acceptance':bool(items) and not missing and not missing_versions and not quality_blockers and not risk_blockers and bool(criteria)}

    from .qa_decisions import register_qa_decisions
    register_qa_decisions(app, conn, actor, require_project_access, is_admin, build_report)

    @app.post('/api/v1/requirements/{rid}/acceptance')
    def decide_requirement_acceptance(rid:str,b:RequirementAcceptanceIn,authorization:str=Header(None)):
        a=actor(authorization)
        if a.get('actor_type')=='AGENT': raise HTTPException(403,'Agent cannot approve or reject requirement acceptance')
        with conn() as c:
            req=c.execute('SELECT * FROM requirements WHERE id=?',(rid,)).fetchone()
            if not req: raise HTTPException(404,'Requirement not found')
            pid=req['project_id']; require_project_access(c,pid,a)
            if not is_admin(a):
                role=c.execute('SELECT role FROM project_members WHERE project_id=? AND member_id=?',(pid,a['id'])).fetchone()
                if not role or role['role'] not in ('owner','manager','reviewer'): raise HTTPException(403,'Reviewer role required')
            if req['status']=='ACCEPTED': raise HTTPException(409,'Requirement is already accepted')
            criteria=json.loads(req['acceptance_criteria'] or '[]')
            verified=list(dict.fromkeys(b.verified_criteria))
            if len(verified)!=len(b.verified_criteria): raise HTTPException(422,'verified_criteria must be unique')
            if any(i<0 or i>=len(criteria) for i in verified): raise HTTPException(422,'verified_criteria contains an unknown criterion index')
            tasks=c.execute("SELECT t.id,t.status,(SELECT COUNT(*) FROM artifacts ar WHERE ar.task_id=t.id) AS artifact_count FROM tasks t WHERE t.requirement_id=? ORDER BY t.id",(rid,)).fetchall()
            latest_versions={x['id']:c.execute('SELECT id,version_number,review_status FROM artifact_versions WHERE task_id=? ORDER BY version_number DESC LIMIT 1',(x['id'],)).fetchone() for x in tasks}
            if b.decision=='APPROVE':
                if not criteria or verified!=list(range(len(criteria))): raise HTTPException(409,'Every acceptance criterion must be explicitly verified')
                pending=[x['id'] for x in tasks if x['status']!='DONE']
                missing=[x['id'] for x in tasks if x['artifact_count']<1]
                pending_versions=[x['id'] for x in tasks if not latest_versions[x['id']] or latest_versions[x['id']]['review_status']!='APPROVED']
                if not tasks or pending or missing or pending_versions:
                    raise HTTPException(409,detail={'message':'Requirement cannot be accepted until every task is DONE and its latest artifact version is approved',
                        'pending_task_ids':pending,'missing_artifact_task_ids':missing,'pending_artifact_version_task_ids':pending_versions})
                quality_blockers=[]
                risk_blockers=[]
                for task_row in tasks:
                    enforce_task_risk_resolution(c,task_row['id'])
                    stage_quality=evaluate_task_quality_for_stage(c,task_row['id'],'ACCEPTANCE')
                    if stage_quality['blocked']:
                        quality_blockers.append(stage_quality)
                if quality_blockers:
                    raise HTTPException(409,detail={'message':'Requirement acceptance is blocked by project artifact quality policy',
                        'quality_blockers':quality_blockers})
                status='ACCEPTED'
            else: status='OPEN'
            stamp=now(); c.execute('UPDATE requirements SET status=? WHERE id=?',(status,rid))
            tenant=c.execute('SELECT tenant_id FROM projects WHERE id=?',(pid,)).fetchone()['tenant_id']
            accepted_versions=[{'task_id':x['id'],'artifact_version_id':latest_versions[x['id']]['id'],
                'version_number':latest_versions[x['id']]['version_number']} for x in tasks if latest_versions[x['id']]]
            payload={'project_id':pid,'requirement_id':rid,'decision':b.decision,'status':status,'verified_criteria':verified,
                'acceptance_criteria':criteria,'comment':b.comment,'task_ids':[x['id'] for x in tasks],
                'artifact_versions':accepted_versions}
            eid=event(c,'requirement.acceptance.'+b.decision.lower(),a['id'],None,payload,tenant_override=tenant)
            return {'requirement_id':rid,'status':status,'decision':b.decision,'event_id':eid,'decided_at':stamp,
                'verified_criteria':verified,'artifact_versions':accepted_versions}
