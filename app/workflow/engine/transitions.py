"""Workflow task transition and stage-gate services."""
import json
from fastapi import HTTPException
from app.core.technical_acceptance import lock_technical_requirement, require_confirmed_technical_delivery
from app.workflow.engine.governance import project_workflow_config

def build_workflow_transition_services(*, begin_serialized_write, _lock_agent_policy_task, task_project, active_workflow_run_stages, project_workflow_config, enforce_workflow_exit, enforce_workflow_transition, enforce_workflow_stage, enforce_project_gate, project_gate_config, _close_task_agent_grants, event, now, _agent_ctx):
    """Bind application runtime dependencies without importing app.main."""
    def enforce_task_review_request(c,tid,a):
        """Apply REVIEW-stage gates when progress is used to request human review."""
        pid=task_project(c,tid)
        if not pid: raise HTTPException(404,'Task not found')
        task_row=c.execute('SELECT status FROM tasks WHERE id=?',(tid,)).fetchone()
        workflow_stages=active_workflow_run_stages(c,pid,tid,task_row['status'] if task_row else None)
        if workflow_stages is None:
            workflow_stages=project_workflow_config(c,pid).get('stages',[])
        if not any(x.get('key')=='REVIEW' for x in workflow_stages):
            raise HTTPException(409,'REVIEW stage is not configured in the active Workflow snapshot')
        if a.get('actor_type')=='AGENT':
            gate_rows=c.execute('SELECT gate_key FROM project_gates WHERE project_id=?',(pid,)).fetchall()
            for gate_row in gate_rows:
                gate_key=gate_row['gate_key']
                gate=project_gate_config(c,pid,gate_key)
                if not gate or not gate.get('enabled',True) or gate.get('applies_to','DONE')!='REVIEW':
                    continue
                if gate.get('required_roles'):
                    raise HTTPException(403,'Agent cannot satisfy human role gates')
                enforce_project_gate(c,pid,gate_key,a['id'],tid,'REVIEW')
            return
        enforce_workflow_stage(c,pid,'REVIEW',a['id'],tid,workflow_stages)

    def enforce_agent_execution_acceptance(c,pid,tid):
        """Require every current-Run Agent execution to succeed and every artifact to be human-approved."""
        project=c.execute('SELECT tenant_id FROM projects WHERE id=?',(pid,)).fetchone()
        if not project:
            raise HTTPException(404,'Project not found')
        from app.workflow.stores.agent_execution import task_execution_acceptance_blockers
        blockers=task_execution_acceptance_blockers(
            c,tenant_id=project['tenant_id'],project_id=pid,task_id=tid)
        if blockers:
            raise HTTPException(409,detail={
                'message':'Agent execution deliverables must be completed and human-approved before this Task can enter DONE',
                'gate_key':'AGENT_EXECUTION_ACCEPTANCE',
                'task_id':tid,
                'blockers':blockers,
            })

    def enforce_orchestrated_stage_exit(c,pid,tid,target_stage):
        """An AGENT stage may exit only when the owning active Run says it is ready."""
        project=c.execute('SELECT tenant_id FROM projects WHERE id=?',(pid,)).fetchone()
        if not project:
            raise HTTPException(404,'Project not found')
        run=c.execute("""SELECT id,status,current_stage_key,workflow_snapshot_json
            FROM workflow_runs WHERE tenant_id=? AND project_id=? AND task_id=? AND status='ACTIVE'
            ORDER BY started_at DESC LIMIT 1""",(project['tenant_id'],pid,tid)).fetchone()
        if not run:
            return None
        try:
            snapshot=json.loads(run['workflow_snapshot_json'] or '[]')
        except (TypeError,ValueError):
            raise HTTPException(409,detail={'message':'Workflow Run snapshot is invalid','gate_key':'WORKFLOW_RUN_SNAPSHOT_INVALID','workflow_run_id':run['id']})
        if not isinstance(snapshot,list) or not snapshot or any(not isinstance(item,dict) or not item.get('key') for item in snapshot):
            raise HTTPException(409,detail={'message':'Workflow Run snapshot must be a non-empty list of keyed stages','gate_key':'WORKFLOW_RUN_SNAPSHOT_INVALID','workflow_run_id':run['id']})
        stage_keys=[str(item['key']).upper() for item in snapshot]
        if len(stage_keys)!=len(set(stage_keys)):
            raise HTTPException(409,detail={'message':'Workflow Run snapshot contains duplicate stage keys','gate_key':'WORKFLOW_RUN_SNAPSHOT_INVALID','workflow_run_id':run['id']})
        stages={str(x.get('key') or '').upper():x for x in snapshot if isinstance(x,dict)}
        current_key=str(run['current_stage_key'] or '').upper()
        current=stages.get(current_key)
        if not current:
            raise HTTPException(409,detail={'message':'Current Workflow Run stage is missing from its snapshot','gate_key':'WORKFLOW_RUN_STAGE_MISMATCH','workflow_run_id':run['id'],'workflow_run_stage':current_key})
        task_row=c.execute('SELECT status FROM tasks WHERE id=?',(tid,)).fetchone()
        task_key=str(task_row['status'] or '').upper() if task_row else ''
        if not ((task_key==current_key) or (task_key=='READY' and current_key in ('OPEN','READY')) or (task_key in ('IN_PROGRESS','BLOCKED') and current_key not in ('REVIEW','DONE','CANCELLED','CLOSED','ARCHIVED'))):
            raise HTTPException(409,detail={'message':'Task status and active Workflow Run stage are inconsistent','gate_key':'WORKFLOW_RUN_STAGE_MISMATCH','workflow_run_id':run['id'],'task_status':task_key,'workflow_run_stage':current_key})
        node_type=str((current.get('node_config') or {}).get('node_type') or ('SYSTEM' if current_key=='DONE' else 'MANUAL')).upper()
        if node_type != 'AGENT':
            return None
        rows=c.execute("""SELECT id,stage_key,status,worker_outcome,attempt_count,max_retries,available_at,superseded_by_execution_id
            FROM workflow_agent_executions WHERE tenant_id=? AND project_id=? AND task_id=? AND workflow_run_id=?
              AND superseded_by_execution_id IS NULL ORDER BY created_at,id""",
            (project['tenant_id'],pid,tid,run['id'])).fetchall()
        executions=[]
        for row in rows:
            artifacts=c.execute("""SELECT id,review_status FROM workflow_agent_execution_artifacts
                WHERE tenant_id=? AND execution_id=? ORDER BY created_at,id""",
                (project['tenant_id'],row['id'])).fetchall()
            executions.append({**dict(row),'artifacts':[dict(item) for item in artifacts]})
        from app.workflow.engine.orchestrator import evaluate_workflow_orchestration
        decision=evaluate_workflow_orchestration(
            workflow_snapshot=snapshot,current_stage_key=current_key,executions=executions)
        if decision.get('decision') != 'READY_FOR_NEXT_STAGE':
            raise HTTPException(409,detail={
                'message':'Workflow Orchestrator has not approved leaving the current Agent stage',
                'gate_key':'WORKFLOW_ORCHESTRATION',
                'workflow_run_id':run['id'],
                'current_stage_key':current_key,
                'target_stage':target_stage,
                'orchestration':decision,
            })
        if str(decision.get('next_stage_key') or '').upper() != str(target_stage or '').upper():
            raise HTTPException(409,detail={
                'message':'Requested target does not match the Orchestrator next stage',
                'gate_key':'WORKFLOW_ORCHESTRATION',
                'workflow_run_id':run['id'],
                'expected_target_stage':decision.get('next_stage_key'),
                'requested_target_stage':target_stage,
                'orchestration':decision,
            })
        return {'workflow_run_id':run['id'],**decision}

    def transition_task_workflow(c,tid,target_stage,actor_member_id,comment=''):
        begin_serialized_write(c)
        if target_stage == 'DONE':
            lock_technical_requirement(c, tid)
        _lock_agent_policy_task(c,tid)
        from app.api.requirements.versioned_acceptance import protect_accepted_pilot_task
        protect_accepted_pilot_task(c, tid)
        pid=task_project(c,tid)
        if not pid: raise HTTPException(404,'Task not found')
        task=c.execute('SELECT status,progress FROM tasks WHERE id=? FOR UPDATE',(tid,)).fetchone()
        if not task: raise HTTPException(404,'Task not found')
        # Pin every transition gate to the ACTIVE Run snapshot, never mutable project config.
        workflow_stages=active_workflow_run_stages(c,pid,tid,task['status'])
        if workflow_stages is None: workflow_stages=project_workflow_config(c,pid).get('stages',[])
        project_row=c.execute('SELECT tenant_id FROM projects WHERE id=?',(pid,)).fetchone()
        active_run=c.execute("""SELECT current_stage_key FROM workflow_runs
            WHERE tenant_id=? AND project_id=? AND task_id=? AND status='ACTIVE'
            ORDER BY started_at DESC LIMIT 1""",(project_row['tenant_id'],pid,tid)).fetchone()
        if active_run:
            enforce_workflow_exit(c,pid,active_run['current_stage_key'],actor_member_id,workflow_stages)
        enforce_orchestrated_stage_exit(c,pid,tid,target_stage)
        enforce_workflow_transition(c,pid,task['status'],target_stage,workflow_stages)
        enforce_workflow_stage(c,pid,target_stage,actor_member_id,tid,workflow_stages)
        if target_stage == 'DONE':
            require_confirmed_technical_delivery(c,tid)
            enforce_agent_execution_acceptance(c,pid,tid)
        progress=100 if target_stage=='DONE' else (100 if target_stage=='REVIEW' else task['progress'])
        stamp=now()
        c.execute('UPDATE tasks SET status=?,progress=?,updated_at=? WHERE id=?',(target_stage,progress,stamp,tid))
        if target_stage in ('DONE','CANCELLED','CLOSED','ARCHIVED'):
            _close_task_agent_grants(c,tid,target_stage,actor_member_id,stamp)
        eid=event(c,'task.workflow.transitioned',actor_member_id,tid,{'from_status':task['status'],'to_status':target_stage,'comment':comment})
        from app.workflow.stores.runs import record_workflow_transition
        project_row=c.execute('SELECT tenant_id FROM projects WHERE id=?',(pid,)).fetchone()
        active_run=c.execute("""SELECT id,current_stage_key,workflow_snapshot_json FROM workflow_runs
            WHERE tenant_id=? AND project_id=? AND task_id=? AND status='ACTIVE'
            ORDER BY started_at DESC LIMIT 1""",
            (project_row['tenant_id'],pid,tid)).fetchone()
        workflow_stages=[]
        if active_run:
            try:
                snapshot=json.loads(active_run['workflow_snapshot_json'] or '[]')
            except (TypeError,ValueError):
                raise HTTPException(409,detail={'message':'Active Workflow Run snapshot is invalid; refusing to use mutable project configuration','gate_key':'WORKFLOW_RUN_SNAPSHOT_INVALID','workflow_run_id':active_run['id']})
            if not isinstance(snapshot,list) or not snapshot or any(not isinstance(item,dict) or not item.get('key') for item in snapshot):
                raise HTTPException(409,detail={'message':'Active Workflow Run snapshot must be a non-empty list of keyed stages','gate_key':'WORKFLOW_RUN_SNAPSHOT_INVALID','workflow_run_id':active_run['id']})
            keys=[str(item['key']).upper() for item in snapshot]
            if len(keys)!=len(set(keys)):
                raise HTTPException(409,detail={'message':'Active Workflow Run snapshot contains duplicate stage keys','gate_key':'WORKFLOW_RUN_SNAPSHOT_INVALID','workflow_run_id':active_run['id']})
            current_key=str(active_run['current_stage_key'] or '').upper()
            if current_key not in keys:
                raise HTTPException(409,detail={'message':'Active Workflow Run current stage is absent from its snapshot','gate_key':'WORKFLOW_RUN_STAGE_MISMATCH','workflow_run_id':active_run['id'],'workflow_run_stage':current_key})
            task_key=str(task['status'] or '').upper()
            if not (task_key==current_key or (task_key=='READY' and current_key in ('OPEN','READY'))):
                raise HTTPException(409,detail={'message':'Task status and active Workflow Run stage are inconsistent','gate_key':'WORKFLOW_RUN_STAGE_MISMATCH','workflow_run_id':active_run['id'],'task_status':task_key,'workflow_run_stage':current_key})
            workflow_stages=snapshot
        else:
            # Preserve legacy behavior only for Tasks that do not yet own a Run.
            workflow_stages=project_workflow_config(c,pid).get('stages',[])
        record_workflow_transition(
            c,tenant_id=project_row['tenant_id'],project_id=pid,task_id=tid,
            from_stage=task['status'],to_stage=target_stage,actor_member_id=actor_member_id,
            actor_type='AGENT' if _agent_ctx.get() else 'MEMBER',comment=comment,
            stages=workflow_stages,stamp=stamp)
        return eid
    return {
        "enforce_task_review_request": enforce_task_review_request,
        "enforce_agent_execution_acceptance": enforce_agent_execution_acceptance,
        "enforce_orchestrated_stage_exit": enforce_orchestrated_stage_exit,
        "transition_task_workflow": transition_task_workflow,
    }



def record_task_review_stage(c,pid,tid,actor_member_id,stamp,comment=''):
    """Move the owning Workflow Run into REVIEW when a Task requests human review."""
    project=c.execute('SELECT tenant_id FROM projects WHERE id=?',(pid,)).fetchone()
    if not project:
        raise HTTPException(404,'Project not found')
    active_run=c.execute("""SELECT id,current_stage_key,workflow_snapshot_json FROM workflow_runs
        WHERE tenant_id=? AND project_id=? AND task_id=? AND status='ACTIVE'
        ORDER BY started_at DESC LIMIT 1""",(project['tenant_id'],pid,tid)).fetchone()
    if active_run:
        try:
            stages=json.loads(active_run['workflow_snapshot_json'] or '[]')
        except (TypeError,ValueError):
            raise HTTPException(409,detail={'message':'Cannot request review because the active Workflow Run snapshot is invalid','gate_key':'WORKFLOW_RUN_SNAPSHOT_INVALID'})
        if not isinstance(stages,list) or not stages:
            raise HTTPException(409,detail={'message':'Cannot request review because the active Workflow Run has no valid stage snapshot','gate_key':'WORKFLOW_RUN_SNAPSHOT_INVALID'})
        current_key=str(active_run['current_stage_key'] or '').upper()
        if current_key=='REVIEW':
            return active_run['id']
        by_key={str(item.get('key') or '').upper():item for item in stages if isinstance(item,dict)}
        current=by_key.get(current_key)
        if not current:
            raise HTTPException(409,detail={'message':'Current Workflow Run stage is missing from its snapshot','gate_key':'WORKFLOW_RUN_STAGE_MISMATCH','workflow_run_stage':current_key})
        allowed=[str(key).upper() for key in current.get('next_keys',[]) if isinstance(key,str)]
        if 'REVIEW' not in allowed and current_key not in ('READY','OPEN'):
            raise HTTPException(409,detail={'message':'Workflow Run cannot enter REVIEW from its current stage','gate_key':'WORKFLOW_RUN_TRANSITION_INVALID','workflow_run_stage':current_key,'allowed_next_stages':allowed})
    else:
        stages=project_workflow_config(c,pid).get('stages',[])
    from app.workflow.stores.runs import record_workflow_transition
    return record_workflow_transition(
        c,tenant_id=project['tenant_id'],project_id=pid,task_id=tid,
        from_stage=str(active_run['current_stage_key']) if active_run else 'READY',
        to_stage='REVIEW',actor_member_id=actor_member_id,
        actor_type='MEMBER',comment=comment,stages=stages,stamp=stamp)

def record_task_review_rejection_stage(c,pid,tid,actor_member_id,stamp,comment=''):
    """Return a rejected Task's active Run to the stage that requested human review."""
    project=c.execute('SELECT tenant_id FROM projects WHERE id=?',(pid,)).fetchone()
    if not project:
        raise HTTPException(404,'Project not found')
    run=c.execute("""SELECT id,current_stage_key,workflow_snapshot_json FROM workflow_runs
        WHERE tenant_id=? AND project_id=? AND task_id=? AND status='ACTIVE'
        ORDER BY started_at DESC LIMIT 1""",(project['tenant_id'],pid,tid)).fetchone()
    if not run:
        return None
    try:
        stages=json.loads(run['workflow_snapshot_json'] or '[]')
    except (TypeError,ValueError):
        raise HTTPException(409,detail={'message':'Cannot reopen rejected review because the active Workflow Run snapshot is invalid','gate_key':'WORKFLOW_RUN_SNAPSHOT_INVALID','workflow_run_id':run['id']})
    if not isinstance(stages,list) or not stages or any(not isinstance(x,dict) or not x.get('key') for x in stages):
        raise HTTPException(409,detail={'message':'Cannot reopen rejected review because the active Workflow Run snapshot is invalid','gate_key':'WORKFLOW_RUN_SNAPSHOT_INVALID','workflow_run_id':run['id']})
    current=str(run['current_stage_key'] or '').upper()
    if current!='REVIEW':
        raise HTTPException(409,detail={'message':'Rejected Task is not at REVIEW in its active Workflow Run','gate_key':'WORKFLOW_RUN_STAGE_MISMATCH','workflow_run_id':run['id'],'workflow_run_stage':current})
    prior=c.execute("""SELECT from_stage_key FROM workflow_run_events
        WHERE tenant_id=? AND workflow_run_id=? AND to_stage_key='REVIEW'
        ORDER BY sequence_no DESC LIMIT 1""",(project['tenant_id'],run['id'])).fetchone()
    prior_stage=str(prior['from_stage_key'] or 'READY').upper() if prior else 'READY'
    if prior_stage not in {str(x.get('key') or '').upper() for x in stages}:
        raise HTTPException(409,detail={'message':'Previous Workflow Run stage is missing from its snapshot','gate_key':'WORKFLOW_RUN_SNAPSHOT_INVALID','workflow_run_id':run['id'],'previous_stage':prior_stage})
    from app.workflow.stores.runs import record_workflow_transition
    return record_workflow_transition(
        c,tenant_id=project['tenant_id'],project_id=pid,task_id=tid,
        from_stage='REVIEW',to_stage=prior_stage,actor_member_id=actor_member_id,
        actor_type='MEMBER',comment=comment or 'Human review rejected; return for rework',
        stages=stages,stamp=stamp)

def record_human_task_completion(c,pid,tid,actor_member_id,stamp,comment=''):
    """Synchronize a human-approved Task completion with its owning Workflow Run."""
    project=c.execute('SELECT tenant_id FROM projects WHERE id=?',(pid,)).fetchone()
    if not project:
        raise HTTPException(404,'Project not found')
    active_run=c.execute("""SELECT workflow_snapshot_json FROM workflow_runs
        WHERE tenant_id=? AND project_id=? AND task_id=? AND status='ACTIVE'
        ORDER BY started_at DESC LIMIT 1""",(project['tenant_id'],pid,tid)).fetchone()
    stages=[]
    if active_run:
        try:
            snapshot=json.loads(active_run['workflow_snapshot_json'] or '[]')
        except (TypeError,ValueError):
            raise HTTPException(409,detail={
                'message':'Cannot complete human review because the active Workflow Run snapshot is invalid',
                'gate_key':'WORKFLOW_RUN_SNAPSHOT_INVALID'})
        if not isinstance(snapshot,list) or not snapshot:
            raise HTTPException(409,detail={
                'message':'Cannot complete human review because the active Workflow Run has no valid stage snapshot',
                'gate_key':'WORKFLOW_RUN_SNAPSHOT_INVALID'})
        current=c.execute("""SELECT current_stage_key FROM workflow_runs
            WHERE tenant_id=? AND project_id=? AND task_id=? AND status='ACTIVE'
            ORDER BY started_at DESC LIMIT 1""",(project['tenant_id'],pid,tid)).fetchone()
        current_key=str(current['current_stage_key'] or '').upper() if current else ''
        if current_key != 'REVIEW':
            raise HTTPException(409,detail={
                'message':'Task is awaiting review but its Workflow Run is not at the REVIEW stage',
                'gate_key':'WORKFLOW_RUN_STAGE_MISMATCH',
                'workflow_run_stage':current_key or None,
                'task_status':'REVIEW'})
        stages=snapshot
    else:
        # Legacy tasks without a Run are baselined from the current project config.
        stages=project_workflow_config(c,pid).get('stages',[])
    from app.workflow.stores.runs import record_workflow_transition
    record_workflow_transition(
        c,tenant_id=project['tenant_id'],project_id=pid,task_id=tid,
        from_stage='REVIEW',to_stage='DONE',actor_member_id=actor_member_id,
        actor_type='MEMBER',comment=comment,stages=stages,stamp=stamp)
