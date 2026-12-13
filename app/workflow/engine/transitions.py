"""Workflow Run review-stage transition services."""
import json
from fastapi import HTTPException
from app.workflow.engine.governance import project_workflow_config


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
