"""Requirement CRUD and acceptance decision API routes."""
from __future__ import annotations
import json
from fastapi import Header, HTTPException
from app.core.schemas import RequirementAcceptanceIn
from app.api.requirements.versioned_acceptance import (
    current_baseline, lock_acceptance_requirement, require_acceptance_reviewer,
    register_versioned_acceptance_routes, verify_versioned_decision, versioned_acceptance_view,
)

def register_requirement_crud_routes(
    app, conn, actor, require_project_access, require_project_planning_access,
    is_admin, evaluate_task_quality_for_stage, enforce_task_risk_resolution, event, now,
):
    register_versioned_acceptance_routes(app, conn, actor, require_project_access, is_admin, event, now)

    @app.get('/api/v1/requirements/{rid}/acceptance-report')
    def requirement_acceptance_report(rid:str,authorization:str=Header(None)):
        a=actor(authorization)
        with conn() as c:
            req=c.execute('SELECT * FROM requirements WHERE id=?',(rid,)).fetchone()
            if not req: raise HTTPException(404,'Requirement not found')
            require_project_access(c,req['project_id'],a)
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
            pid = req['project_id']
            tenant = c.execute('SELECT tenant_id FROM projects WHERE id=?', (pid,)).fetchone()['tenant_id']
            baseline = current_baseline(c, tenant, pid, rid)
            versioned = None
            if baseline and a.get('actor_type') != 'AGENT':
                versioned, _, _ = versioned_acceptance_view(c, tenant, pid, rid, baseline)
                if quality_blockers:
                    versioned['blockers'].append('QUALITY_BLOCKED')
                if risk_blockers:
                    versioned['blockers'].append('RISK_BLOCKED')
            ready = bool(items) and not missing and not missing_versions and not quality_blockers and not risk_blockers
            ready = ready and (bool(versioned and not versioned['blockers']) if baseline else bool(criteria))
            return {'requirement_id':rid,'project_id':req['project_id'],'title':req['title'],'status':req['status'],
                'acceptance_criteria':[{'index':i,'text':v} for i,v in enumerate(criteria)],'task_count':len(items),
                'tasks':items,'all_tasks_done':bool(items) and all(x['status']=='DONE' for x in items),
                'missing_delivery_evidence_task_ids':missing,'missing_artifact_version_task_ids':missing_versions,
                'quality_blockers':quality_blockers,'risk_blockers':risk_blockers,
                'ready_for_acceptance':ready, 'versioned_acceptance':versioned}
    
    @app.post('/api/v1/requirements/{rid}/acceptance')
    def decide_requirement_acceptance(rid:str,b:RequirementAcceptanceIn,authorization:str=Header(None)):
        a=actor(authorization)
        if a.get('actor_type')=='AGENT': raise HTTPException(403,'Agent cannot approve or reject requirement acceptance')
        with conn() as c:
            req, project = lock_acceptance_requirement(c, rid, a, require_project_access, must_be_active=False)
            pid, tenant = project['id'], project['tenant_id']
            require_acceptance_reviewer(c, pid, a, is_admin)
            criteria=json.loads(req['acceptance_criteria'] or '[]')
            verified=list(dict.fromkeys(b.verified_criteria))
            baseline = current_baseline(c, tenant, pid, rid)
            view, request_sha = None, None
            if baseline:
                if project['status'] != 'ACTIVE':
                    raise HTTPException(409, 'Project is closed')
                view, request_sha, prior = verify_versioned_decision(c, tenant, pid, req, baseline, b, a)
                if prior:
                    candidate = view['candidate']
                    return {'requirement_id':rid,'status':'ACCEPTED' if b.decision=='APPROVE' else 'OPEN',
                        'decision':b.decision,'event_id':prior['event_id'],'decided_at':prior['decided_at'],
                        'snapshot_sha256':candidate['snapshot_sha256'],'verified_criterion_ids':b.verified_criterion_ids,
                        'idempotent_replay':True}
            else:
                if req['status']=='ACCEPTED': raise HTTPException(409,'Requirement is already accepted')
                if b.snapshot_sha256 is not None or b.verified_criterion_ids:
                    raise HTTPException(409,'Requirement is not using versioned acceptance')
                if len(verified)!=len(b.verified_criteria): raise HTTPException(422,'verified_criteria must be unique')
                if any(i<0 or i>=len(criteria) for i in verified): raise HTTPException(422,'verified_criteria contains an unknown criterion index')
            tasks=c.execute("SELECT t.id,t.status,(SELECT COUNT(*) FROM artifacts ar WHERE ar.task_id=t.id) AS artifact_count FROM tasks t WHERE t.requirement_id=? ORDER BY t.id",(rid,)).fetchall()
            latest_versions={x['id']:c.execute('SELECT id,version_number,review_status FROM artifact_versions WHERE task_id=? ORDER BY version_number DESC LIMIT 1',(x['id'],)).fetchone() for x in tasks}
            if b.decision=='APPROVE':
                if not baseline and (not criteria or verified!=list(range(len(criteria)))): raise HTTPException(409,'Every acceptance criterion must be explicitly verified')
                pending=[x['id'] for x in tasks if x['status']!='DONE']
                missing=[x['id'] for x in tasks if x['artifact_count']<1]
                pending_versions=[x['id'] for x in tasks if not latest_versions[x['id']] or latest_versions[x['id']]['review_status']!='APPROVED']
                if not tasks or pending or missing or pending_versions:
                    raise HTTPException(409,detail={'message':'Requirement cannot be accepted until every task is DONE and its latest artifact version is approved',
                        'pending_task_ids':pending,'missing_artifact_task_ids':missing,'pending_artifact_version_task_ids':pending_versions})
                quality_blockers=[]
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
            accepted_versions=[{'task_id':x['id'],'artifact_version_id':latest_versions[x['id']]['id'],
                'version_number':latest_versions[x['id']]['version_number']} for x in tasks if latest_versions[x['id']]]
            payload={'project_id':pid,'requirement_id':rid,'decision':b.decision,'status':status,'verified_criteria':verified,
                'acceptance_criteria':criteria,'comment':b.comment,'task_ids':[x['id'] for x in tasks],
                'artifact_versions':accepted_versions}
            if view:
                payload.update({'snapshot_sha256':view['candidate']['snapshot_sha256'],
                    'baseline_id':baseline['id'],'verified_criterion_ids':b.verified_criterion_ids})
                payload.pop('acceptance_criteria')
                payload.pop('verified_criteria')
            eid=event(c,'requirement.acceptance.'+b.decision.lower(),a['id'],None,payload,tenant_override=tenant)
            result = {'requirement_id':rid,'status':status,'decision':b.decision,'event_id':eid,'decided_at':stamp,
                'verified_criteria':verified if not view else [],'artifact_versions':accepted_versions}
            if view:
                candidate = view['candidate']
                c.execute("""INSERT INTO acceptance_receipts
                    (tenant_id,project_id,requirement_id,baseline_id,snapshot_sha256,decision,request_sha256,
                     snapshot,event_id,decided_by,decided_at) VALUES(?,?,?,?,?,?,?,?::jsonb,?,?,?)""",
                    (tenant,pid,rid,baseline['id'],candidate['snapshot_sha256'],b.decision,request_sha,
                     json.dumps({'baseline':baseline,'candidate':candidate,'decision':b.decision,
                         'verified_criterion_ids':b.verified_criterion_ids,'comment':b.comment}),
                     eid,a['id'],stamp))
                result.update({'snapshot_sha256':candidate['snapshot_sha256'],
                    'verified_criterion_ids':b.verified_criterion_ids,'idempotent_replay':False})
            return result
