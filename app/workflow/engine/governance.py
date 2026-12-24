"""Workflow governance and transition policy services.

Pure workflow policy functions live here; API handlers remain in app/api.
The module owns the immutable default governance policy and gate rules.
"""
import json
from fastapi import HTTPException
from app.workflow.schemas.nodes import validate_workflow_node_config


def project_role(c,pid,actor_value):
    row=c.execute('SELECT role FROM project_members WHERE project_id=? AND member_id=?',(pid,actor_value['id'])).fetchone()
    return row['role'] if row else None

DEFAULT_PROJECT_WORKFLOW={'enabled':True,'stages':[{'key':'READY','name':'需求进入','order':1,'approval_role':'none','sla_seconds':None,'next_keys':['IN_PROGRESS','REVIEW']},{'key':'IN_PROGRESS','name':'执行','order':2,'approval_role':'none','sla_seconds':172800,'next_keys':['REVIEW']},{'key':'REVIEW','name':'评审验收','order':3,'approval_role':'reviewer','sla_seconds':86400,'next_keys':['DONE']},{'key':'DONE','name':'完成交付','order':4,'approval_role':'none','sla_seconds':None,'next_keys':[],'run_status':'COMPLETED'}]}
SYSTEM_GOVERNANCE_GATES={
    'REVIEW_REQUIRED':{'enabled':True,'required_roles':['reviewer'],'required_evidence':True,'required_all_tasks_done':False,'applies_to':'DONE'},
    'DELIVERY_EVIDENCE':{'enabled':True,'required_roles':['owner','manager','reviewer'],'required_evidence':True,'required_all_tasks_done':True,'applies_to':'DONE'}
}

def project_workflow_config(c,pid):
    row=c.execute('SELECT config FROM project_workflows WHERE project_id=?',(pid,)).fetchone()
    cfg=json.loads(row['config']) if row else DEFAULT_PROJECT_WORKFLOW
    stages=cfg.get('stages',[])
    keys={x.get('key') for x in stages}
    for index,stage in enumerate(stages):
        try:
            stage['node_config']=validate_workflow_node_config(stage.get('key',''),stage.get('node_config'))
        except (ValueError, TypeError) as exc:
            raise HTTPException(422,detail={'message':'Invalid stored Workflow node configuration','stage_key':stage.get('key'),'errors':str(exc)}) from exc
        next_keys=stage.get('next_keys')
        if not isinstance(next_keys,list) or not next_keys:
            stage['next_keys']=[stages[index+1]['key']] if index+1<len(stages) else []
        else:
            stage['next_keys']=[str(x).strip().upper() for x in next_keys if str(x).strip().upper() in keys]
    return cfg

def active_workflow_run_stages(c,pid,tid,task_status=None):
    project=c.execute('SELECT tenant_id FROM projects WHERE id=?',(pid,)).fetchone()
    if not project: raise HTTPException(404,'Project not found')
    run=c.execute("""SELECT id,current_stage_key,workflow_snapshot_json FROM workflow_runs
        WHERE tenant_id=? AND project_id=? AND task_id=? AND status='ACTIVE'
        ORDER BY started_at DESC LIMIT 1""",(project['tenant_id'],pid,tid)).fetchone()
    if not run: return None
    try: stages=json.loads(run['workflow_snapshot_json'] or '[]')
    except (TypeError,ValueError):
        raise HTTPException(409,detail={'message':'Workflow Run snapshot is invalid','gate_key':'WORKFLOW_RUN_SNAPSHOT_INVALID','workflow_run_id':run['id']})
    if not isinstance(stages,list) or not stages or any(not isinstance(x,dict) or not isinstance(x.get('key'),str) or not x.get('key').strip() for x in stages):
        raise HTTPException(409,detail={'message':'Workflow Run snapshot must be a non-empty list of keyed stages','gate_key':'WORKFLOW_RUN_SNAPSHOT_INVALID','workflow_run_id':run['id']})
    keys=[x['key'].strip().upper() for x in stages]
    if len(keys)!=len(set(keys)):
        raise HTTPException(409,detail={'message':'Workflow Run snapshot contains duplicate stage keys','gate_key':'WORKFLOW_RUN_SNAPSHOT_INVALID','workflow_run_id':run['id']})
    current=str(run['current_stage_key'] or '').upper()
    if current not in keys:
        raise HTTPException(409,detail={'message':'Current Workflow Run stage is missing from its snapshot','gate_key':'WORKFLOW_RUN_STAGE_MISMATCH','workflow_run_id':run['id'],'workflow_run_stage':current})
    if task_status is not None:
        task_key=str(task_status or '').upper()
        if not ((task_key==current) or (task_key=='READY' and current in ('OPEN','READY')) or (task_key in ('IN_PROGRESS','BLOCKED') and current not in ('REVIEW','DONE','CANCELLED','CLOSED','ARCHIVED'))):
            raise HTTPException(409,detail={'message':'Task status and active Workflow Run stage are inconsistent','gate_key':'WORKFLOW_RUN_STAGE_MISMATCH','workflow_run_id':run['id'],'task_status':task_key,'workflow_run_stage':current})
    return stages

def enforce_workflow_transition(c,pid,current_stage,target_stage,workflow_stages=None):
    if current_stage==target_stage: return
    stages=workflow_stages if workflow_stages is not None else project_workflow_config(c,pid).get('stages',[])
    effective_current=current_stage
    if current_stage=='READY' and not any(x.get('key')=='READY' for x in stages) and any(x.get('key')=='OPEN' for x in stages):
        effective_current='OPEN'
    current=next((x for x in stages if x.get('key')==effective_current),None)
    target=next((x for x in stages if x.get('key')==target_stage),None)
    if not current: raise HTTPException(409,detail={'message':'Current task status is not part of the configured workflow','current_stage':current_stage})
    if not target and target_stage in ('CANCELLED','CLOSED','ARCHIVED'):
        target={'key':target_stage,'name':target_stage,'approval_role':'none','next_keys':[]}
    if not target: raise HTTPException(409,detail={'message':'Target workflow stage is not configured','stage_key':target_stage})
    allowed=current.get('next_keys',[])
    if target_stage not in allowed:
        # RC9 compatibility: tasks created before the explicit transition graph existed may still be READY.
        # Allow a direct READY -> REVIEW request so existing projects are not bricked; new visual workflows should model this edge explicitly.
        if target_stage not in ('CANCELLED','CLOSED','ARCHIVED') and not (current_stage=='READY' and target_stage=='REVIEW'):
            raise HTTPException(409,detail={'message':'Workflow transition is not allowed','from_stage':current_stage,'to_stage':target_stage,'allowed_next_stages':allowed})

def project_gate_config(c,pid,gate_key):
    if gate_key in SYSTEM_GOVERNANCE_GATES: return SYSTEM_GOVERNANCE_GATES[gate_key]
    row=c.execute('SELECT config FROM project_gates WHERE project_id=? AND gate_key=?',(pid,gate_key)).fetchone()
    return json.loads(row['config']) if row else None

PROJECT_GATE_ROLES = frozenset(("owner", "manager", "reviewer", "member"))


def project_gate_roles_valid(cfg):
    roles = cfg.get("required_roles", [])
    return isinstance(roles, list) and all(isinstance(role, str) and role in PROJECT_GATE_ROLES for role in roles)


def validated_project_gate_roles(cfg, gate_key, *, configuring=False):
    """Never convert former duty gates to new role grants, including for admins."""
    if not project_gate_roles_valid(cfg):
        message = ("Gate required roles must be project roles only" if configuring
                   else "Gate requires configuration review: use project roles only")
        raise HTTPException(422 if configuring else 409, detail={
            "code": "INVALID_GATE_REQUIRED_ROLES", "message": message, "gate_key": gate_key,
        })
    return cfg.get("required_roles", [])


def enforce_project_gate(c,pid,gate_key,actor_member_id,task_id=None,target_stage='DONE'):
    cfg=project_gate_config(c,pid,gate_key)
    if not cfg or not cfg.get('enabled',True) or cfg.get('applies_to','DONE')!=target_stage: return
    roles = validated_project_gate_roles(cfg, gate_key)
    if roles:
        platform=c.execute('SELECT role,tenant_id FROM members WHERE id=?',(actor_member_id,)).fetchone()
        if not platform or not (platform['role']=='admin' and platform['tenant_id']=='tenant-default'):
            member_role=project_role(c,pid,{'id':actor_member_id})
            if member_role not in roles:
                raise HTTPException(403,f'Gate {gate_key} requires one of: {", ".join(roles)}')
    if task_id and cfg.get('required_evidence'):
        if c.execute('SELECT 1 FROM artifacts WHERE task_id=? LIMIT 1',(task_id,)).fetchone() is None:
            raise HTTPException(409,detail={'message':f'Gate {gate_key} requires delivery evidence','gate_key':gate_key,'task_id':task_id})
    if task_id and cfg.get('required_all_tasks_done'):
        row=c.execute('SELECT requirement_id FROM tasks WHERE id=?',(task_id,)).fetchone()
        if row:
            pending=c.execute("SELECT id FROM tasks WHERE requirement_id=? AND status!='DONE' AND id!=?",(row['requirement_id'],task_id)).fetchall()
            if pending: raise HTTPException(409,detail={'message':f'Gate {gate_key} requires all other requirement tasks to be DONE before this task closes','gate_key':gate_key,'pending_task_ids':[x['id'] for x in pending]})

def enforce_workflow_exit(c,pid,current_stage,actor_member_id,workflow_stages=None):
    platform_admin=c.execute("SELECT 1 FROM members WHERE id=? AND role='admin' AND tenant_id='tenant-default'",(actor_member_id,)).fetchone()
    if platform_admin:
        return
    stages=workflow_stages if workflow_stages is not None else project_workflow_config(c,pid).get('stages',[])
    stage=next((x for x in stages if x.get('key')==current_stage),None)
    if not stage: raise HTTPException(409,detail={'message':'Current task status is not part of the configured workflow','current_stage':current_stage})
    approval_role=stage.get('approval_role','none')
    approval_member_id=stage.get('approval_member_id')
    if approval_member_id:
        if approval_member_id!=actor_member_id:
            raise HTTPException(403,f'Leaving workflow stage {current_stage} requires the configured approver')
    elif approval_role!='none':
        role=project_role(c,pid,{'id':actor_member_id})
        if role!=approval_role:
            raise HTTPException(403,f'Leaving workflow stage {current_stage} requires {approval_role} role')

def enforce_workflow_stage(c,pid,stage_key,actor_member_id,task_id=None,workflow_stages=None):
    stages=workflow_stages if workflow_stages is not None else project_workflow_config(c,pid).get('stages',[])
    stage=next((x for x in stages if x.get('key')==stage_key),None)
    if not stage and stage_key in ('CANCELLED','CLOSED','ARCHIVED'):
        stage={'key':stage_key,'name':stage_key,'approval_role':'none'}
    if not stage: raise HTTPException(409,detail={'message':'Target workflow stage is not configured','stage_key':stage_key})
    for gate_key in [x['gate_key'] for x in c.execute('SELECT gate_key FROM project_gates WHERE project_id=?',(pid,)).fetchall()]:
        enforce_project_gate(c,pid,gate_key,actor_member_id,task_id,stage_key)
# Legacy task-review API compatibility: REVIEW remains optional in user-defined Workflows; the 1.1 Runtime does not hardcode it.
