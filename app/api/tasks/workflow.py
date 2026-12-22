"""Task Workflow transition API."""
from __future__ import annotations
import json
from fastapi import Header, HTTPException

def register_task_workflow_transition_route(
    app, conn, actor, require_member_actor, task_project, active_workflow_run_stages,
    project_workflow_config, is_admin, require_project_access, require_task_access,
    enforce_workflow_transition, enforce_workflow_stage, enforce_task_quality_stage,
    transition_task_workflow, event, sync_work_package_parent, enforce_orchestrated_stage_exit,
    enforce_task_review_request, record_task_review_stage,
):
    def require_transition_authority(c,pid,tid,a,current,target):
        if is_admin(a):
            return
        if current in ('REVIEW','DONE') or target == 'DONE':
            require_project_access(c,pid,a,write=True)
        else:
            require_task_access(c,tid,a,assigned_only=True)

    @app.post('/api/v1/tasks/{tid}/workflow-transition')
    def transition_task_workflow_endpoint(tid:str,b:dict,authorization:str=Header(None),idempotency_key:str=Header(None)):
        a=actor(authorization)
        require_member_actor(a)
        target=str(b.get('target_stage','')).strip().upper(); comment=str(b.get('comment',''))[:4000]
        if not target: raise HTTPException(422,'target_stage is required')
        if target=='BLOCKED': raise HTTPException(409,'BLOCKED is controlled by the task blocked endpoint')
        with conn() as c:
            pid=task_project(c,tid)
            if not pid: raise HTTPException(404,'Task not found')
            current=c.execute('SELECT status FROM tasks WHERE id=?',(tid,)).fetchone()['status']
            published = c.execute("""SELECT id,status,current_stage_key,workflow_version_id
                FROM workflow_runs WHERE project_id=? AND task_id=? ORDER BY started_at DESC,id DESC LIMIT 1""",
                (pid,tid)).fetchone()
            if published and published['workflow_version_id']:
                require_transition_authority(c,pid,tid,a,current,target)
                require_task_access(c,tid,a)
                raise HTTPException(409,detail={
                    'code':'PUBLISHED_WORKFLOW_REQUIRED',
                    'message':'发布版任务请在同一 Run 的执行中心办理步骤或门禁；运行完成后，请有权审核人选择「确认任务交付」。',
                    'project_id':pid,'task_id':tid,'workflow_run_id':published['id'],'workflow_run_status':published['status'],
                    'workflow_run_stage':published['current_stage_key'],'task_status':current,
                })
            workflow_stages=active_workflow_run_stages(c,pid,tid,current)
            if workflow_stages is None: workflow_stages=project_workflow_config(c,pid).get('stages',[])
            stage=next((x for x in workflow_stages if x.get('key')==target),None)
            if not stage and target not in ('CANCELLED','CLOSED','ARCHIVED'):
                raise HTTPException(409,'Target workflow stage is not configured')
            if not stage: stage={'key':target,'name':target,'approval_role':'none'}
            if a.get('actor_type')=='AGENT' and (target=='DONE' or stage.get('approval_role','none') not in ('none',None,'')):
                raise HTTPException(403,'Agent cannot enter approval or completion stages; human review is required')
            current=c.execute('SELECT status FROM tasks WHERE id=?',(tid,)).fetchone()['status']
            require_transition_authority(c,pid,tid,a,current,target)
            scoped_key=f'workflow:{a["id"]}:{tid}:{idempotency_key}' if idempotency_key else None
            if scoped_key:
                prior=c.execute('SELECT id,payload FROM events WHERE idempotency_key=?',(scoped_key,)).fetchone()
                if prior:
                    if prior['payload']!=json.dumps({'target_stage':target,'comment':comment}): raise HTTPException(409,'Idempotency-Key was already used with a different workflow transition')
                    return {'task_id':tid,'target_stage':target,'event_id':prior['id'],'idempotent_replay':True}
            current=c.execute('SELECT status FROM tasks WHERE id=?',(tid,)).fetchone()['status']
            enforce_workflow_transition(c,pid,current,target,workflow_stages)
            enforce_workflow_stage(c,pid,target,a['id'],tid,workflow_stages)
            quality_result=enforce_task_quality_stage(c,tid,target)
            eid=transition_task_workflow(c,tid,target,a['id'],comment)
            event(c,'task.quality_stage.checked',a['id'],tid,{'target_stage':target,'quality_gate':quality_result})
            sync_work_package_parent(c,tid,a['id'],'workflow_transition_'+target.lower())
            if scoped_key:
                # The transition event itself is the idempotent record; attach a unique companion event only when needed.
                c.execute('UPDATE events SET idempotency_key=?,payload=? WHERE id=? AND idempotency_key IS NULL',(scoped_key,json.dumps({'target_stage':target,'comment':comment}),eid))
            run_row=c.execute("""SELECT id FROM workflow_runs
                WHERE project_id=? AND task_id=? ORDER BY updated_at DESC,started_at DESC LIMIT 1""",
                (pid,tid)).fetchone()
            orchestration=None
            if run_row:
                from app.workflow.api.agent_execution import _completion_orchestration_decision
                project_tenant=c.execute('SELECT tenant_id FROM projects WHERE id=?',(pid,)).fetchone()
                orchestration=_completion_orchestration_decision(
                    c,tenant_id=project_tenant['tenant_id'],project_id=pid,
                    task_id=tid,workflow_run_id=run_row['id'])
            return {'task_id':tid,'status':target,'event_id':eid,
                    'orchestration':orchestration,'stage_advanced':True}
