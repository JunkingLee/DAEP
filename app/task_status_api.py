"""Task progress and blocked-state APIs."""
from __future__ import annotations
import json
from fastapi import Header, HTTPException
from app.schemas import ProgressIn

def register_task_status_routes(
            app, conn, actor, require_agent_task_grant, require_task_access, task_project,
            active_workflow_run_stages, project_workflow_config, enforce_workflow_transition,
            enforce_orchestrated_stage_exit, enforce_task_review_request, enforce_task_quality_stage,
            record_task_review_stage, sync_work_package_parent, event,
):
    @app.post('/api/v1/tasks/{tid}/progress')
        def progress(tid:str,b:ProgressIn,authorization:str=Header(None),idempotency_key:str=Header(None)):
            a=actor(authorization)
            with conn() as c:
                    if a.get('actor_type')=='AGENT':
                            require_agent_task_grant(c,a,tid,'task.progress.report')
                            if b.progress==100:
                raise HTTPException(403,'Agent cannot request task review')
                    else:
                            require_task_access(c,tid,a,assigned_only=True)
                    pid=task_project(c,tid)
                    current_status=c.execute('SELECT status FROM tasks WHERE id=?',(tid,)).fetchone()['status']
                    if b.progress==100:
                            workflow_stages=active_workflow_run_stages(c,pid,tid,current_status)
                            if workflow_stages is None: workflow_stages=project_workflow_config(c,pid).get('stages',[])
                            enforce_workflow_transition(c,pid,current_status,'REVIEW',workflow_stages)
                            # A progress-based review request must not bypass an active Agent
                            # stage's Orchestrator decision or its human Artifact approvals.
                            enforce_orchestrated_stage_exit(c,pid,tid,'REVIEW')
                            enforce_task_review_request(c,tid,a)
                            enforce_task_quality_stage(c,tid,'REVIEW')
                            active_packages=c.execute("SELECT w.child_task_id,t.status FROM task_work_packages w JOIN tasks t ON t.id=w.child_task_id WHERE w.parent_task_id=? AND w.status='ACTIVE'",(tid,)).fetchall()
                            if active_packages:
                pending=[x['child_task_id'] for x in active_packages if x['status']!='DONE']
                missing=[x['child_task_id'] for x in active_packages if c.execute('SELECT 1 FROM artifacts WHERE task_id=? LIMIT 1',(x['child_task_id'],)).fetchone() is None]
                if pending or missing:
                    raise HTTPException(409,detail={'message':'Parent task cannot request review until all active work packages are approved and have delivery evidence','pending_work_packages':pending,'missing_artifacts':missing})
                    if a.get('actor_type')=='AGENT' and b.progress==100:
                            if c.execute('SELECT 1 FROM artifacts WHERE task_id=? LIMIT 1',(tid,)).fetchone() is None:
                raise HTTPException(409,'Agent must submit at least one artifact before requesting review')
                    identity=a.get('agent_id') if a.get('actor_type')=='AGENT' else a['id']
                    scoped_key=f"{identity}:{tid}:{idempotency_key}" if idempotency_key else None
                    if scoped_key:
                            prior=c.execute('SELECT id,payload FROM events WHERE idempotency_key=?',(scoped_key,)).fetchone()
                            if prior:
                prior_payload=json.loads(prior['payload'] or '{}')
                prior_payload.pop('actor_type',None); prior_payload.pop('agent_id',None)
                if prior_payload != b.model_dump(): raise HTTPException(409,'Idempotency-Key was already used with a different payload')
                return {'event_id':prior['id'],'task_id':tid,'progress':b.progress,'idempotent_replay':True}
                    stamp=now()
                    c.execute('UPDATE tasks SET progress=?,status=?,updated_at=? WHERE id=?',(b.progress,'REVIEW' if b.progress==100 else ('IN_PROGRESS' if b.progress>0 else 'READY'),stamp,tid))
                    if b.progress==100:
                            record_task_review_stage(c,pid,tid,a['id'],stamp,str(b.note or '')[:4000])
                    if a.get('actor_type')!='AGENT':
                            sync_work_package_parent(c,tid,a['id'],'progress_updated')
                    eid=event(c,'task.progress.updated',a['id'],tid,b.model_dump(),scoped_key)
            return {'event_id':eid,'task_id':tid,'progress':b.progress}
    @app.post('/api/v1/tasks/{tid}/blocked')
        def blocked(tid:str,b:dict,authorization:str=Header(None)):
            a=actor(authorization)
            with conn() as c:
                    if a.get('actor_type')=='AGENT':
                            require_agent_task_grant(c,a,tid,'task.blocked.report')
                    else:
                            require_task_access(c,tid,a,assigned_only=True)
                    c.execute("UPDATE tasks SET status='BLOCKED',updated_at=? WHERE id=?",(now(),tid))
                    if a.get('actor_type')!='AGENT':
                            sync_work_package_parent(c,tid,a['id'],'blocked')
                    eid=event(c,'task.blocked',a['id'],tid,b)
            return {'event_id':eid,'status':'BLOCKED'}

