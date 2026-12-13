import json
from fastapi import Header, HTTPException
from app.core.schemas import WorkResultIn

def register_work_result_route(app, conn, actor, require_member_actor, begin_serialized_write, require_task_access, DATABASE_URL, task_project, active_workflow_run_stages, project_workflow_config, enforce_workflow_transition, enforce_orchestrated_stage_exit, now, record_task_review_stage, sync_work_package_parent, event):
    @app.post('/api/v1/tasks/{tid}/work-result')
    def report_work_result(tid:str,b:WorkResultIn,authorization:str=Header(None)):
        a=actor(authorization)
        require_member_actor(a)
        with conn() as c:
            begin_serialized_write(c)
            require_task_access(c,tid,a,assigned_only=True)
            package_sql='SELECT w.id,w.parent_task_id,w.status,w.correlation_id,w.assignee_member_id,t.status AS task_status FROM task_work_packages w JOIN tasks t ON t.id=w.child_task_id WHERE w.child_task_id=?'
            if DATABASE_URL.startswith(('postgresql://','postgres://')): package_sql += ' FOR UPDATE'
            package=c.execute(package_sql,(tid,)).fetchone()
            if not package: raise HTTPException(404,'Task is not a registered work package')
            identity=a.get('agent_id') if a.get('actor_type')=='AGENT' else a['id']
            key=f"work-result:{identity}:{tid}:{b.idempotency_key}" if b.idempotency_key else None
            payload={'outcome':b.outcome,'summary':b.summary,'work_package_id':package['id'],'correlation_id':package['correlation_id'],'parent_task_id':package['parent_task_id']}
            if key:
                prior=c.execute('SELECT id,payload FROM events WHERE idempotency_key=?',(key,)).fetchone()
                if prior:
                    prior_payload=json.loads(prior['payload'] or '{}')
                    prior_payload.pop('actor_type',None); prior_payload.pop('agent_id',None)
                    if prior_payload!=payload: raise HTTPException(409,'Idempotency key was used with a different result')
                    return {'task_id':tid,'status':'REVIEW' if b.outcome=='COMPLETE' else 'BLOCKED','event_id':prior['id'],'idempotent_replay':True}
            if package['status']!='ACTIVE': raise HTTPException(409,'Work package is no longer active')
            if b.outcome=='COMPLETE':
                count=c.execute('SELECT COUNT(*) AS n FROM artifacts WHERE task_id=?',(tid,)).fetchone()['n']
                if count<1: raise HTTPException(409,'Submit at least one artifact before reporting completion')
                package_pid=task_project(c,tid)
                workflow_stages=active_workflow_run_stages(c,package_pid,tid,package['task_status'])
                if workflow_stages is None: workflow_stages=project_workflow_config(c,package_pid).get('stages',[])
                enforce_workflow_transition(c,package_pid,package['task_status'],'REVIEW',workflow_stages)
                # Work Package completion is another path into human review; apply
                # the same Agent-stage exit gate before changing Task status.
                enforce_orchestrated_stage_exit(c,package_pid,tid,'REVIEW')
                status='REVIEW'; progress=100
            else:
                status='BLOCKED'; progress=0
            stamp=now()
            c.execute('UPDATE tasks SET status=?,progress=?,updated_at=? WHERE id=?',(status,progress,stamp,tid))
            if b.outcome=='COMPLETE':
                record_task_review_stage(c,task_project(c,tid),tid,a['id'],stamp,b.summary[:4000])
            sync_work_package_parent(c,tid,package['assignee_member_id'],'work_result_reported')
            eid=event(c,'task.work_package.reported',a['id'],tid,payload,key)
        return {'task_id':tid,'status':status,'event_id':eid,'outcome':b.outcome}
    
