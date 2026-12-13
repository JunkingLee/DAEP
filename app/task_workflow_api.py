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
                workflow_stages=active_workflow_run_stages(c,pid,tid,current)
                if workflow_stages is None: workflow_stages=project_workflow_config(c,pid).get('stages',[])
                stage=next((x for x in workflow_stages if x.get('key')==target),None)
                if not stage and target not in ('CANCELLED','CLOSED','ARCHIVED'):
                    raise HTTPException(409,'Target workflow stage is not configured')
                if not stage: stage={'key':target,'name':target,'approval_role':'none'}
                if a.get('actor_type')=='AGENT' and (target=='DONE' or stage.get('approval_role','none') not in ('none',None,'')):
                    raise HTTPException(403,'Agent cannot enter approval or completion stages; human review is required')
                current=c.execute('SELECT status FROM tasks WHERE id=?',(tid,)).fetchone()['status']
                if is_admin(a): pass
                elif current in ('REVIEW','DONE') or target in ('DONE',):
                    require_project_access(c,pid,a,write=True)
                else:
                    require_task_access(c,tid,a,assigned_only=True)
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
                    from app.workflow_agent_execution_api import _completion_orchestration_decision
                    project_tenant=c.execute('SELECT tenant_id FROM projects WHERE id=?',(pid,)).fetchone()
                    orchestration=_completion_orchestration_decision(
                        c,tenant_id=project_tenant['tenant_id'],project_id=pid,
                        task_id=tid,workflow_run_id=run_row['id'])
                return {'task_id':tid,'status':target,'event_id':eid,
                        'orchestration':orchestration,'stage_advanced':True}



        DEFAULT_ARTIFACT_QUALITY_POLICY = {
            'min_coverage_percent': None,
            'max_failed_tests': None,
            'required_artifact_types': [],
            'require_commit_sha': False,
            'require_test_report': False,
            'require_regression_after_failure': True,
            'stage_overrides': {}
        }
        QUALITY_POLICY_FIELDS = {
            'min_coverage_percent', 'max_failed_tests', 'required_artifact_types',
            'require_commit_sha', 'require_test_report', 'require_regression_after_failure'
        }
